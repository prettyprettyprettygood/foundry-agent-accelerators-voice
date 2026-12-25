"""The scripted assistant handles the turns a conversation takes, so the simulator is worth talking to."""

import pytest
from callbox import open_center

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
    assert "five business days" in answer and answer.endswith("So, should I go ahead?")
    assert chat.caller.record("SO-48215")["status"] == "processing"
    assert "That's cancelled" in await chat.say("Okay, yes.")
    assert chat.caller.record("SO-48215")["status"] == "cancelled"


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


async def test_not_being_understood_twice_leads_to_a_person():
    chat = Chat("retail-orders", "AW-10427")
    assert "I can check an order" in await chat.say("Purple monkey dishwasher.")
    assert "get an associate" in await chat.say("Fish.")
