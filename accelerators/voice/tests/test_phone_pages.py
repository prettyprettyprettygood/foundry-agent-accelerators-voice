"""The staff's pages in a real browser while people call by phone. by_phone.py plays the phone, and Twilio."""

from __future__ import annotations

import re
from array import array

import pytest
from browsing import LISTEN, TONE, accessible, broken_words, follow, held, on_top, someone, too_wide, until, use_phone
from by_phone import NUMBER, Phone, address, by_phone, dials, on_the_line, the_ticket
from conftest import ALLAN, KIM, SAM
from exchange import Exchange
from playwright.async_api import expect
from running import eventually, running
from stand_in import mcp_client, token
from test_admin_page import CLIPBOARD, WIDE

from core import mulaw
from core.tools import Toolbox

THEIRS = {"SipHeader_X-Intent": "returns", "SipHeader_X-Queue": "returns", "SipHeader_X-Call-Id": "ivr-881"}


def loudest(sound: bytes) -> int:
    return max(map(abs, array("h", mulaw.decode(sound))), default=0)


async def in_spanish(service) -> None:
    await service.emit("response.system_tool_arguments.done", response_id="r1", item_id="i1", name="language_detection",
                       arguments='{"language": "es", "reason": "They asked."}')


async def asks_for_a_person(service, reads_along) -> None:
    await service.caller_says("I want to talk to a person")
    assert "associate" in await reads_along.hears()


# ---- the desk --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_an_associate_talks_to_a_caller_on_the_phone(browser, tmp_path, scheme):
    async with (by_phone(tmp_path) as (center, service),
                someone(browser, KIM, script=LISTEN, color_scheme=scheme) as desk):
        phone, reads_along, _ = await on_the_line(center, **THEIRS)
        await in_spanish(service)
        await asks_for_a_person(service, reads_along)
        await desk.goto(f"{center.base}/desk")
        ticket, caller = desk.locator(".ticket"), desk.locator("#caller")
        await expect(ticket.locator(".tag")).to_have_text(["Returns", "Phone", "Spanish"])
        await ticket.click()
        await expect(caller.locator(".tag")).to_have_text([
            "Not verified", "Caller asked for a person", "Returns", "Phone call", "Spanish"])
        await expect(caller.get_by_role("link", name=NUMBER)).to_have_attribute("href", f"tel:{NUMBER}")
        await expect(desk.locator("#sent dt")).to_have_text(["X-Intent", "X-Queue", "X-Call-Id"])
        await expect(desk.locator("#sent dd")).to_have_text(["returns", "returns", "ivr-881"])
        await accessible(desk)

        await desk.get_by_role("button", name="Take this call").press("Enter")
        await expect(desk.locator("#say")).to_contain_text("The caller is on the phone, so you can only talk.")
        for part in ("#message", "#send"):
            await expect(desk.locator(part)).to_be_hidden()
        await expect(desk.locator("#work")).to_be_focused()
        await accessible(desk)
        await eventually(lambda: loudest(phone.heard) > 1000)  # the microphone's beep
        phone.speaks = mulaw.encode(TONE * 3)
        await until(desk, "volume()", lambda level: level > 0.1)

        await caller.get_by_role("button", name="Finish").click()
        await desk.get_by_role("dialog").get_by_role("button", name="Finish").click()
        await phone.over()
        assert phone.steps[-1] == "Hangup"


async def test_on_their_own_phone_nobody_offers_them_to_type(browser, tmp_path):
    phones = Exchange()
    async with by_phone(tmp_path, phones=phones) as (center, service), someone(browser, KIM) as desk:
        _, reads_along, _ = await on_the_line(center)
        await asks_for_a_person(service, reads_along)
        await desk.goto(f"{center.base}/desk")
        await use_phone(desk)
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await phones.picked_up()
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        await expect(desk.locator("#conversation .event").last).to_have_text("You're on your phone.")
        await expect(desk.locator("#say")).to_contain_text("Talk here instead")
        await expect(desk.locator("#say")).to_contain_text("The caller is on the phone, so you can only talk.")


async def test_a_caller_who_hung_up_is_called_back_on_the_number_they_used(browser, tmp_path):
    async with by_phone(tmp_path) as (center, service), someone(browser, KIM) as desk:
        phone, reads_along, _ = await on_the_line(center)
        await asks_for_a_person(service, reads_along)
        await phone.hang_up()
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this one").click()
        talk = desk.locator("#conversation")
        await expect(talk).to_contain_text("The caller isn't on the line.")
        await expect(talk.get_by_role("link")).to_have_attribute("href", f"tel:{NUMBER}")


# ---- supervisors -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_supervisor_reads_along_and_takes_over(browser, tmp_path, scheme):
    async with by_phone(tmp_path) as (center, service), someone(browser, SAM, color_scheme=scheme) as board:
        phone, _, call_id = await on_the_line(center, **THEIRS)
        await in_spanish(service)
        await board.goto(f"{center.base}/supervisor")
        live = board.locator("#live")
        await expect(live.locator(".tag")).to_have_text(["By phone", "With Ava"])
        await expect(board.locator("#lines")).to_contain_text("1 of 20 lines in use")
        for width in (1440, 1100, 800, 375):
            await board.set_viewport_size({"width": width, "height": 800})
            assert await too_wide(board) + await broken_words(board) == [], width

        await live.get_by_role("button", name="Read along").click()
        call = board.locator("#call")
        await expect(call.locator("#said")).to_contain_text("What can I do for you?")
        await service.caller_says("What's your return policy?")
        await expect(call.locator("#said")).to_contain_text("What's your return policy?")
        facts = call.locator("#call-facts")
        await expect(facts).to_contain_text(f"Calls from{NUMBER}LanguageSpanish")
        await expect(facts).to_contain_text("X-Intentreturns")
        await accessible(board)
        assert await too_wide(board) == []

        await call.get_by_role("button", name="Take over").click()
        await expect(board).to_have_url(re.compile("/desk"))
        await expect(board.locator("#only-talk")).to_be_visible()
        ticket = await the_ticket(center)
        assert (ticket["call_id"], ticket["claimed_by"]["name"]) == (call_id, SAM.name)
        await eventually(lambda: loudest(phone.heard) > 1000)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_call_that_foundry_answers_says_why_nobody_can_join(browser, scheme):
    async with (running(phone=True, phone_number="+14255550199") as center,
                someone(browser, SAM, color_scheme=scheme) as board, someone(browser, KIM) as desk):
        tools, why = Toolbox(center.engine), "Foundry answers this number by itself, so nobody can read along or join."
        reference = tools.call("begin_call", {"call_ref": "none"})["call_ref"]
        await board.goto(f"{center.base}/supervisor")
        live = board.locator("#live")
        await expect(live).to_contain_text(why)
        await expect(live.get_by_role("button")).to_have_text(["Details"])
        await expect(board.locator("#lines")).to_contain_text("0 of 20 lines in use")
        await expect(live).to_contain_text("Not verified yet")
        tools.call("verify_caller", {"call_ref": reference, "account_number": "AW-10427", "code": "482915"})
        await expect(live).to_contain_text("AW-10427")
        await live.get_by_role("button", name="Details").click()
        facts = board.locator("#call-facts")
        await expect(facts).to_contain_text(f"{why} The admin page says how to change that.")
        await expect(board.locator("#call-buttons")).to_be_empty()
        await accessible(board)
        admin = await follow(board, facts.get_by_role("link", name="The admin page"))
        await expect(admin.locator("#rows .link")).to_have_count(50)
        await expect(admin.locator("#line")).to_contain_text("Twilio can send the calls of a number")
        await expect(admin.locator("#phone")).to_be_in_viewport(ratio=1)
        assert await on_top(admin.locator("#phone-title"))

        tools.call("request_handoff", {"call_ref": reference, "reason": "caller_request", "summary": "Help."})
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#conversation")).to_contain_text("still on the phone with Ava, and expects a call")
        await expect(desk.get_by_role("button", name="Take this one")).to_be_visible()
        await expect(desk.locator("#sent")).to_be_empty()


async def test_staff_can_tell_that_nobody_checked_a_yes(browser, monkeypatch):
    """When Foundry answers the phone, the assistant's word is all we have."""
    async with running(phone=True) as center, someone(browser, SAM) as board:
        monkeypatch.setattr(center.engine.actions, "_too_soon", lambda proposal: False)
        tools = Toolbox(center.engine)
        reference = tools.call("begin_call", {"call_ref": "none"})["call_ref"]
        for tool, given in (("verify_caller", {"account_number": "AW-10427", "code": "482915"}),
                            ("propose_action", {"action": "cancel_order", "record_id": "SO-48215"}),
                            ("confirm_action", {"proposal_id": "P1"})):
            result = tools.call(tool, {"call_ref": reference, **given})
        assert result["status"] == "done"
        await board.goto(f"{center.base}/supervisor")
        await board.locator("#live").get_by_role("button", name="Details").click()
        await expect(board.get_by_role("dialog").locator(".item")).to_contain_text(
            "The assistant reported the yes. The app couldn't check it.")


# ---- the address for Twilio ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_an_admin_connects_a_number(browser, tmp_path, scheme):
    options = {"color_scheme": scheme, "script": CLIPBOARD, "viewport": WIDE}
    async with by_phone(tmp_path) as (center, _), someone(browser, ALLAN, **options) as page:
        line, dialog = page.locator("#line"), page.get_by_role("dialog", name="The address for Twilio")

        async def shown_once() -> str:
            shown = await dialog.get_by_label("Address").input_value()
            where = rf"127\.0\.0\.1:{center.port}/phone/retail-orders"
            assert re.fullmatch(rf"https://twilio:[\w-]{{32,}}@{where}", shown)
            await expect(dialog).to_contain_text("Twilio can't reach 127.0.0.1.")
            return shown

        await page.goto(f"{center.base}/admin")
        await page.get_by_role("button", name="Create the address").press("Enter")
        first = await shown_once()
        await accessible(page)
        await dialog.get_by_role("button", name="Copy").click()
        await expect(dialog.locator("#toasts")).to_contain_text("Select the address, and copy it yourself.")
        await page.evaluate("window.allowed = true")
        await dialog.get_by_role("button", name="Copy").click()
        await expect(dialog.locator("#toasts")).to_contain_text("Copied.")
        assert await page.evaluate("copied") == first
        await dialog.get_by_role("button", name="Done").click()
        await expect(line).to_contain_text("Last callNone yet")
        await expect(line).to_contain_text("by Allan Deyoung")
        await expect(line).to_contain_text("Choose Webhook, paste the address, and choose HTTP POST.")
        await expect(line.get_by_role("button", name="Replace the address")).to_be_visible()
        assert first not in await page.content()
        await accessible(page)

        await Phone(center, first).dial()
        await page.reload()
        await expect(line).to_contain_text(re.compile(r"Last call\w{3} \d+, .*, to \+14255550199"))
        await expect(line).not_to_contain_text("paste the address")

        await line.get_by_role("button", name="Replace the address").click()
        await page.get_by_role("dialog").get_by_role("button", name="Replace it").click()
        second = await shown_once()
        assert second != first
        await page.keyboard.press("Escape")
        await expect(line).to_contain_text("Last callNone yet")
        assert await Phone(center, first).ask(first) is None

        await line.get_by_role("button", name="Remove it").click()
        await page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        await line.get_by_role("button", name="Remove it").click()
        await page.get_by_role("dialog").get_by_role("button", name="Remove it").click()
        await expect(page.locator("#toasts")).to_contain_text("Removed.")
        await expect(line.get_by_role("button")).to_have_text(["Create the address"])
        assert await Phone(center, second).ask(second) is None


async def test_the_button_for_the_address_never_moves_away_from_the_mouse(browser, tmp_path):
    async with by_phone(tmp_path) as (center, _), someone(browser, ALLAN) as page:
        create = page.get_by_role("button", name="Create the address")
        async with held(page, "**/api/admin/report*") as decided:  # the numbers above it
            await page.goto(f"{center.base}/admin")
            await decided.wait()
            await page.wait_for_timeout(300)
            await expect(create).to_have_count(0)
        await expect(create).to_be_visible()


async def test_two_admins_connect_a_number_at_the_same_time(browser, tmp_path):
    async with by_phone(tmp_path) as (center, _), someone(browser, ALLAN, expected="409") as page:
        line, dialog = page.locator("#line"), page.get_by_role("dialog")
        others = "Somebody else has changed the address"
        await page.goto(f"{center.base}/admin")
        await expect(line.get_by_role("button")).to_have_text(["Create the address"])
        await address(center)
        await line.get_by_role("button", name="Create the address").click()
        await expect(page.locator("#toasts")).to_contain_text(others)
        await expect(line.get_by_role("button", name="Replace the address")).to_be_visible()

        await address(center)
        await line.get_by_role("button", name="Replace the address").click()
        await dialog.get_by_role("button", name="Replace it").click()
        await expect(dialog).to_contain_text(others)
        await dialog.get_by_role("button", name="Cancel").click()
        await line.get_by_role("button", name="Replace the address").click()
        await dialog.get_by_role("button", name="Replace it").click()
        await expect(dialog.get_by_label("Address")).to_have_value(re.compile("https://twilio:"))
        await dialog.get_by_role("button", name="Done").click()

        await center.ask(ALLAN, "POST", "/api/admin/phone/delete")
        await page.get_by_role("button", name="Refresh").click()
        await expect(line.get_by_role("button")).to_have_text(["Create the address"])


async def test_a_password_that_nobody_can_look_up_later_is_shown_in_any_case(browser, tmp_path):
    async with by_phone(tmp_path) as (center, _), someone(browser, ALLAN) as page:
        await address(center)
        await page.goto(f"{center.base}/admin")
        await page.locator("#line").get_by_role("button", name="Replace the address").click()
        async with held(page, "**/api/admin/phone") as decided:
            await page.get_by_role("dialog").get_by_role("button", name="Replace it").click()
            await decided.wait()
            await page.keyboard.press("Escape")
            await expect(page.get_by_role("dialog")).to_have_count(0)
        made = await page.get_by_role("dialog").get_by_label("Address").input_value()
        assert await Phone(center, made).ask(made), "that's the one that works now"


async def test_a_supervisor_only_sees_whether_a_number_is_connected(browser, tmp_path):
    async with by_phone(tmp_path) as (center, _), someone(browser, SAM) as page:
        line = page.locator("#line")
        await page.goto(f"{center.base}/admin")
        await expect(line).to_contain_text("An admin can create the address that Twilio needs for that.")
        await dials(center)
        await page.reload()
        await expect(line).to_contain_text("An admin can replace or remove the address.")
        await expect(line.get_by_role("button")).to_have_count(0)
        for width in (1440, 1100, 800, 375):
            await page.set_viewport_size({"width": width, "height": 800})
            assert await too_wide(page) + await broken_words(page) == [], width


# ---- what the assistant can do ---------------------------------------------------------------------------------------

async def test_the_assistants_page_knows_both_ways_a_number_gets_here(browser, tmp_path):
    async with by_phone(tmp_path, phone_number="+14255550199") as (center, _), someone(browser, SAM) as page:
        arriving = page.locator("#arriving")

        async def shows(text: str) -> None:
            await page.goto(f"{center.base}/assistant")
            await expect(arriving).to_contain_text(text)

        center.engine.pack.meta["voice"]["otherLanguages"] = {"es-US": "Spanish"}
        await shows("By phoneNot connected")
        await expect(arriving).to_contain_text("Speaks English and Spanish.")
        phone = Phone(center, await address(center))
        await shows("By phoneNo call yetThe address for Twilio is ready.")
        await phone.dial()
        await shows("By phoneOnThe number is +14255550199.")
    async with by_phone(tmp_path, phone=True, phone_number="+14255550100") as (center, _):
        async with mcp_client(center.base, token()) as tools, someone(browser, SAM) as page:
            await tools.call_tool("begin_call", {"call_ref": "none"})
            await dials(center)
            await page.goto(f"{center.base}/assistant")
            await expect(page.locator("#arriving")).to_contain_text(
                "By phoneOnThe numbers are +14255550100 and +14255550199.")
