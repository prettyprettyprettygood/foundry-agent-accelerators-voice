"""The scripted assistant handles the turns a conversation takes, so the simulator is worth talking to."""

import re

import pytest
from callbox import open_center
from conftest import PACKS, ROOT, SAM

from core.links.dialogue import Dialogue


class Chat:
    """A caller and the scripted assistant, with the real call center in between."""

    def __init__(self, pack: str, account: str):
        self.center = open_center(pack)
        self.caller, loaded = self.center.browser_call(), self.center.engine.pack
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
    assert chat.caller.doc["outcome"] == outcome


async def test_a_person_is_offered_when_a_supervisor_steps_in_before_the_yes():
    chat = Chat("retail-orders", "AW-10427")
    assert (await chat.verified("Cancel order SO-48215.")).endswith("Should I go ahead?")
    chat.center.desk.change_settings(SAM, {"ai_actions": False})
    assert (await chat.say("Yes, please.")).endswith("Would you like me to get an associate?")
    assert chat.caller.record("SO-48215")["status"] == "processing"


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
    table = re.findall(r"^\| (.+) \|$", re.split(rf"^## {heading}$", page, flags=re.M)[1].split("\n## ")[0], re.M)
    return [row.split(" | ") for row in table[1:]]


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

    proposals = chat.center.engine.actions.all(chat.caller.id)
    decided = {"executed": "Done", "needs_associate": "Needs an associate", "not_eligible": "Policy says no"}
    if chat.caller.doc["handoff"]:
        assert result == "Person at once" and not proposals and not chat.caller.doc.get("account")
    else:
        assert result == (decided[proposals[-1]["status"]] if proposals else "Answered")
    known = " ".join([*heard, *(proposal["decision"]["reason"] for proposal in proposals)])
    promised = re.findall(r'"([^"]+)"|(\$[\d,.]*\d)', what_happens)
    assert not [quote or amount for quote, amount in promised if (quote or amount).lower() not in known.lower()]


@pytest.mark.parametrize("pack", WITH_PAGE)
def test_the_page_introduces_everybody_and_everything_there_is_to_try(pack):
    loaded = Chat(pack, rows(pack, "Customers")[0][1]).center.engine.pack
    people = {account["id"]: account for account in loaded.seed()[0]}
    assert rows(pack, "Customers") == [[people[caller["account"]]["name"], caller["account"],
                                        people[caller["account"]]["code"], caller["about"]]
                                       for caller in loaded.demo["callers"]]
    said = {(name, re.match(r'"([^"]+)"', lines)[1]) for name, lines, *_ in rows(pack, "What to say")}
    assert said == {(people[caller["account"]]["name"].split()[0], line)
                    for caller in loaded.demo["callers"] for line in caller["try"]}
