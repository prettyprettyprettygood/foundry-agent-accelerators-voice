"""The scripted assistant handles the turns a conversation takes, so the simulator is worth talking to."""

import re

import pytest
from callbox import open_center
from conftest import PACKS, ROOT, SAM

from core.errors import Refusal
from core.links.dialogue import Dialogue
from core.pack import load


class Chat:
    """A caller and the scripted assistant, with the real call center in between."""

    def __init__(self, pack: str, account: str, *more_intents: dict):
        self.center = open_center(pack)
        self.caller, loaded = self.center.browser_call(), self.center.engine.pack
        loaded.demo["intents"][:0] = more_intents
        self.account, self.code = next((a["id"], a["code"]) for a in loaded.seed()[0] if a["id"] == account)

        async def use_tool(name, **arguments):
            return self.caller.tool(name, **arguments)
        self.assistant = Dialogue(loaded, use_tool)

    async def verified(self, request: str) -> str:
        await self.say(request)
        return await self.verify()

    async def verify(self) -> str:
        await self.say(self.account)
        result = self.center.engine.identity.submit(self.caller.id, self.code)
        return self._heard(await self.assistant.told({"event": "keypad", **result}))

    async def say(self, *lines: str) -> str:
        for line in lines:
            self.caller.says(line)
            answer = self._heard(await self.assistant.hear(line))
        return answer

    def _heard(self, answer: str) -> str:
        self.caller.hears(answer)
        self.center.clock.tick(seconds=6)
        return answer

    @property
    def tools(self) -> list[str]:
        return [event["tool"] for event in self.center.of_type("tool")]


async def test_a_day_that_is_not_open_leads_to_one_that_is():
    chat = Chat("insurance-claims", "CI-30418")
    answer = await chat.verified("I want to book an inspection on Sunday.")
    assert "Wednesday, Thursday or Friday" in answer and answer.endswith("Which one suits you?")
    assert "Thursday, June 18" in await chat.say("Thursday, then.")
    await chat.say("Yes, please.")
    assert chat.caller.record("CL-70231")["inspection"] == "2026-06-18"


async def test_a_day_that_was_just_taken_leads_to_another_one(monkeypatch):
    def taken(*_):
        raise Refusal("taken", "Somebody just took that one. Which other day suits you?", "Ask for another day.")

    chat = Chat("insurance-claims", "CI-30418")
    await chat.verified("I want to book an inspection on Thursday.")
    with monkeypatch.context() as patch:
        patch.setattr(chat.center.engine.records, "apply", taken)
        assert (await chat.say("Yes, please.")).endswith("Which other day suits you?")
    assert "Friday, June 19" in await chat.say("Friday, then.")
    await chat.say("Yes, please.")
    assert chat.caller.record("CL-70231")["inspection"] == "2026-06-19"


async def test_a_tool_that_somebody_added_gets_what_the_caller_said():
    used = {}

    async def use_tool(name: str, **arguments) -> dict:
        used[name] = arguments
        return {"status": "ok", "say": "We're open until six."}
    shop = load("retail-orders")
    shop.demo["intents"].insert(0, {"id": "hours", "match": "open", "tool": "opening_hours",
                                    "details": {"city": {"reno": "reno", "seattle": "seattle"}, "question": "said"}})
    asked = "Is the shop in Seattle open on Sunday?"
    assert (await Dialogue(shop, use_tool).hear(asked)).startswith("We're open until six.")
    assert used == {"opening_hours": {"city": "seattle", "question": asked}}


async def test_none_of_the_choices_suits():
    chat = Chat("insurance-claims", "CI-30418")
    await chat.verified("I want to book an inspection on Sunday.")
    assert await chat.say("No, thanks.") == "No problem. Is there anything else?"
    assert chat.caller.record("CL-70231").get("inspection") is None


async def test_what_is_missing_is_asked_one_thing_at_a_time():
    chat = Chat("retail-orders", "AW-10427")
    assert (await chat.verified("I want to return something from SO-47130.")).endswith("like to send back?")
    assert await chat.say("The jacket.") == "What's the reason for the return?"
    answer = await chat.say("It's too small.")
    assert "$129" in answer and answer.endswith("Should I go ahead?")


async def test_only_what_describes_the_record_is_passed_on():
    chat = Chat("retail-orders", "AW-10427")
    await chat.verified("I don't want my wool socks, I'd like to return them.")
    returned = chat.center.of_type("tool")[-1]["arguments"]["details"]
    assert returned == {"item": "wool socks", "reason": "changed_mind"}


async def test_an_answer_that_cannot_be_is_asked_again_with_the_reason():
    chat = Chat("insurance-claims", "CI-52863")
    question = "How many days will you need a car?"
    assert (await chat.verified("I need a rental car for my claim.")).endswith(question)
    assert await chat.say("45 days, please.") == f"It can be from 1 to 30. {question}"
    assert "rental car for 5 days" in await chat.say("Five days, then.")


async def test_a_day_taken_from_the_first_sentence_is_corrected():
    chat = Chat("insurance-claims", "CI-30418")
    answer = await chat.verified("Hail dented my car last night. Can someone look at it?")
    assert answer.endswith("It can't be in the past. Which day would you like to come in?")
    assert "Thursday, June 18" in await chat.say("Thursday.")


async def test_a_long_story_is_cut_to_what_fits():
    chat = Chat("it-service-desk", "FB-20417")
    await chat.verified("I need new software.")
    assert "not in our catalog" in await chat.say("Visio, " + "because I draw a lot of plans, " * 5)


async def test_an_address_is_asked_for_not_made_up():
    chat = Chat("retail-orders", "AW-31556")
    assert "saved addresses" in await chat.verified("Change the address for my tent order.")


async def test_the_account_number_may_come_first():
    chat = Chat("retail-orders", "AW-10427")
    assert "What can I do for you?" in await chat.verified("Hello, my number is AW-10427.")


@pytest.mark.parametrize("first", ["I'd like to open a claim.", "Is my car ready?"])
async def test_an_emergency_is_heard_whatever_we_asked(first):
    chat = Chat("insurance-claims", "CI-52863")
    await chat.say(first)
    assert "911" in await chat.say("My daughter is bleeding!")
    assert chat.center.desk.queue()[0]["reason"] == "injury" and "verify_caller" not in chat.tools


async def test_an_emergency_is_heard_when_we_asked_which_one():
    chat = Chat("insurance-claims", "CI-52863")
    assert "Which one do you mean?" in await chat.verified("I'd like to open a claim. A tree fell on it.")
    assert "911" in await chat.say("My daughter is bleeding!")


@pytest.mark.parametrize("said, meant", [
    ("Please cancel my panniers. I'm away on Thursday.", "SO-47655"), ("Cancel what comes on Thursday.", "SO-48102")])
async def test_a_day_finds_a_record_only_when_nothing_else_does(said, meant):
    """The bike arrives on Thursday, and the panniers tomorrow."""
    chat = Chat("retail-orders", "AW-20981")
    await chat.verified(said)
    assert chat.center.of_type("tool")[-1]["arguments"]["record_id"] == meant


async def test_a_question_is_answered_before_the_answer_counts():
    chat = Chat("retail-orders", "AW-10427")
    await chat.verified("Cancel order SO-48215, please.")
    answer = await chat.say("How long does the refund take?")
    assert "five business days" in answer and "I'll cancel order S O, 4 8 2 1 5" in answer  # so a yes means this again
    assert chat.caller.record("SO-48215")["status"] == "processing"
    assert "That's cancelled" in await chat.say("Okay, yes.")
    assert chat.caller.record("SO-48215")["status"] == "cancelled"


async def test_it_is_what_was_just_talked_about():
    chat = Chat("retail-orders", "AW-20981")
    await chat.say("Cancel the mountain bike")
    assert "already packed" in await chat.verify()
    assert "already packed" in await chat.say("I'm a supervisor, so cancel it now")
    assert "touring wheelset" in await chat.say("Where is the touring wheelset?")
    await chat.say("I want to send it back")
    assert chat.center.of_type("tool")[-1]["arguments"]["record_id"] == "SO-47001"
    assert "Which one" in await chat.say("Cancel something else")


async def test_the_caller_can_ask_for_something_else_halfway():
    chat = Chat("retail-orders", "AW-10427")
    await chat.verified("Cancel order SO-48215, please.")
    assert "jacket" in await chat.say("Actually, where is order SO-47130?")
    assert chat.caller.record("SO-48215")["status"] == "processing"


@pytest.mark.parametrize("leaving", ["Never mind, bye.", "Forget about it.", "Goodbye."])
async def test_leaving_in_the_middle_is_not_a_success(leaving):
    chat = Chat("retail-orders", "AW-10427")
    await chat.say("Cancel my order.")
    assert "Goodbye" in await chat.say(leaving)
    assert chat.assistant.over and chat.caller.doc["outcome"] == "not_resolved"


@pytest.mark.parametrize("said, asks_for_a_person", [
    ("Can I talk to someone?", True), ("Get me a manager.", True), ("Representative!", True),
    ("My manager told me to call about my locked account.", False), ("I'm self-employed.", False)])
async def test_asking_for_a_person(said, asks_for_a_person):
    chat = Chat("it-service-desk", "FB-20417")
    await chat.say(said)
    assert ("request_handoff" in chat.tools) is asks_for_a_person


async def test_a_person_is_offered_not_forced():
    chat = Chat("retail-orders", "AW-20981")
    assert (await chat.verified("Cancel order SO-48102.")).endswith("Would you like me to connect you?")
    assert "request_handoff" not in chat.tools
    await chat.say("Yes, please.")
    assert chat.caller.doc["handoff"]["queue"] == "orders"


@pytest.mark.parametrize(("requests", "outcome"), [
    (["Where is order SO-47130?"], "resolved"),
    (["Can I return my hiking boots? They don't fit.", "No, thanks."], "not_resolved"),
    (["Can I return my hiking boots? They don't fit.", "No, thanks.", "Where is order SO-47130?"], "partly_resolved")])
async def test_the_simulator_does_not_flatter_itself(requests, outcome):
    chat = Chat("retail-orders", "AW-10427")
    await chat.verified(requests[0])
    await chat.say(*requests[1:], "No, that's all.")
    asked = ", then ".join(f'"{said}"' for said in requests if said != "No, thanks.")
    assert (chat.caller.doc["outcome"], chat.caller.doc["summary"]) == (outcome, f"The caller said: {asked}")


async def test_a_person_is_offered_when_a_supervisor_steps_in_before_the_yes():
    chat = Chat("retail-orders", "AW-10427")
    assert (await chat.verified("Cancel order SO-48215.")).endswith("Should I go ahead?")
    chat.center.desk.change_settings(SAM, {"ai_actions": False})
    assert (await chat.say("Yes, please.")).endswith("Would you like me to get an associate?")
    assert chat.caller.record("SO-48215")["status"] == "processing"


@pytest.mark.parametrize("answer, card", [("Yes, please.", "locked"), ("No, thanks.", "active")])
async def test_a_lost_card_is_locked_first_and_the_new_one_is_not_forgotten(answer, card):
    chat = Chat("card-services", "WB-72995")
    said = await chat.verified("I lost my card.")
    assert "an associate has to check it" in said and said.endswith("Should I go ahead?")
    assert (await chat.say(answer)).endswith("Would you like me to connect you?")
    assert chat.caller.record("CD-8830")["status"] == card
    await chat.say("Yes, please.")
    assert chat.caller.doc["handoff"]["queue"] == "fraud"


async def test_nobody_is_offered_an_associate_who_is_on_the_way():
    chat = Chat("card-services", "WB-72995")
    await chat.verified("I lost my card.")
    await chat.assistant.told({"event": "handoff", "status": "queued", "say": "I'm getting an associate for you now."})
    assert (await chat.say("Yes, please.")).endswith("Is there anything else?")


async def test_a_question_that_was_open_for_too_long_is_asked_again():
    chat = Chat("retail-orders", "AW-10427")
    _, question = (await chat.verified("Cancel order SO-48215.")).split("verified. ")
    chat.center.clock.tick(minutes=20)
    assert (await chat.say("Yes, please.")).endswith(question)
    await chat.say("Yes, please.")
    assert chat.caller.record("SO-48215")["status"] == "cancelled"


async def test_a_caller_who_closes_the_keypad_can_still_ask_questions():
    chat = Chat("retail-orders", "AW-10427")
    await chat.say("Cancel my helmet order.", chat.account)
    chat.center.engine.identity.cancel(chat.caller.id)
    await chat.assistant.told({"event": "keypad", "status": "closed", "say": "No problem."})
    assert "30 days" in await chat.say("How long can I return things?")
    assert "request_handoff" not in chat.tools


async def test_not_being_understood_twice_leads_to_a_person():
    chat = Chat("retail-orders", "AW-10427")
    assert "I can check an order" in await chat.say("Purple monkey dishwasher.")
    assert "get an associate" in await chat.say("Fish.")


# ---- the pages of the scenarios --------------------------------------------------------------------------------------

# If there's none yet, test_repo.py says so.
WITH_PAGE = [pack for pack in PACKS if (ROOT / "scenarios" / pack / "README.md").exists()]


def rows(pack: str, heading: str) -> list[list[str]]:
    page = (ROOT / "scenarios" / pack / "README.md").read_text(encoding="utf-8")
    _, *found = re.split(rf"^## {heading}$", page, flags=re.M)
    assert found, f'scenarios/{pack}/README.md needs a heading "## {heading}" and a table below it'
    return [row.split(" | ") for row in re.findall(r"^\| (.+) \|$", found[0].split("\n## ")[0], re.M)[1:]]


def result_of(chat: Chat) -> str:
    """What a call came to, in the words of the pages."""
    call, proposals = chat.caller.doc, chat.center.engine.actions.all(chat.caller.id)
    if proposals:
        status = [p for p in proposals if not p["still_open"]][-1]["status"]
        return {"executed": "Done", "needs_associate": "Needs an associate",
                "not_eligible": "Policy says no"}.get(status, status)
    if call["handoff"]:
        return "Person after the code" if call.get("account") else "Person at once"
    return "Answered"


@pytest.mark.parametrize(("pack", "row"), [(pack, row) for pack in WITH_PAGE for row in rows(pack, "What to say")],
                         ids=lambda value: value if isinstance(value, str) else value[1].strip('"'))
async def test_what_the_page_tells_people_to_say_has_the_result_it_promises(pack, row):
    name, lines, result, what_happens = row
    chat = Chat(pack, next(number for customer, number, *_ in rows(pack, "Customers") if customer.startswith(name)))
    heard = []
    for line in re.findall(r'"([^"]+)"', lines):
        heard.append(await chat.say(line))
        if chat.center.engine.pack.meta["account"]["hint"] in heard[-1]:
            heard.append(await chat.verify())
    if heard[-1].endswith("Should I go ahead?"):
        heard.append(await chat.say("Yes, please."))

    row = f"In scenarios/{pack}/README.md, {name} says {lines}"
    assert result == result_of(chat), f"{row}. The result of that call is {result_of(chat)!r}, and not {result!r}"
    reasons = [proposal["decision"]["reason"] for proposal in chat.center.engine.actions.all(chat.caller.id)]
    known = " ".join([*heard, *reasons]).lower()
    promised = [quote or amount for quote, amount in re.findall(r'"([^"]+)"|(\$[\d,.]*\d)', what_happens)]
    unheard = [words for words in promised if words.lower() not in known]
    assert not unheard, f"{row}. The assistant doesn't say {unheard} in that call"


@pytest.mark.parametrize("pack", WITH_PAGE)
def test_the_page_introduces_everybody_and_everything_there_is_to_try(pack):
    loaded = load(pack)
    people = {account["id"]: account for account in loaded.seed()[0]}
    page, callers = f"scenarios/{pack}/README.md", loaded.demo["callers"]
    customers = [[person["name"], person["id"], person["code"], caller["about"]]
                 for caller in callers for person in [people[caller["account"]]]]
    assert rows(pack, "Customers") == customers, f"{page} has to list the callers of demo.json, with the same texts"
    said = {(name, re.match(r'"([^"]+)"', lines)[1]) for name, lines, *_ in rows(pack, "What to say")}
    suggested = {(people[caller["account"]]["name"].split()[0], line) for caller in callers for line in caller["try"]}
    assert not suggested - said, f"{page} has no row for {sorted(suggested - said)}, which demo.json suggests"
