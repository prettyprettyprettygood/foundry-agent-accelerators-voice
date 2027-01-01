"""The pages around the phones that ring for callers, in a real browser. test_forwarding.py has the calls themselves."""

from __future__ import annotations

import asyncio

import pytest
from browsing import TONE, accessible, broken_words, follow, on_top, say, someone, take_call, too_wide
from by_number import ADELE, DIEGO, by_number
from conftest import ALLAN, KIM, SAM
from exchange import waits
from playwright.async_api import Page, expect
from running import eventually, running
from stand_in import gate, voice_service
from test_admin_page import WIDE
from test_forwarding import OFFER, SOON, add, both, listed, no_time_to_lose, takes_it

from core import dialer

__all__ = ["no_time_to_lose"]  # a fixture


async def fits(page: Page) -> None:
    for width in (1440, 1100, 800, 375):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await too_wide(page) + await broken_words(page) == [], width
    await page.set_viewport_size(WIDE)


# ---- the list on the admin page --------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_an_admin_says_whose_phones_ring(browser, scheme):
    options = {"color_scheme": scheme, "viewport": WIDE, "expected": "422|409"}
    async with by_number() as (center, twilio), someone(browser, ALLAN, **options) as page:
        phones, dialog, toasts = page.locator("#phones"), page.get_by_role("dialog"), page.locator("#toasts")
        await page.goto(f"{center.base}/admin")
        await expect(phones).to_contain_text("They hear who's waiting, and take the call with a 1.")
        await page.get_by_role("link", name="Phones").click()
        await expect(page.locator("#phone h2")).to_be_in_viewport()
        assert await on_top(page.locator("#phone h2"))
        await phones.get_by_role("button", name="Add a number").press("Enter")
        await dialog.get_by_label("Whose phone is it?").fill("Adele Vance")
        await dialog.get_by_label("Number").fill("425 555 0111")
        await accessible(page)
        await dialog.get_by_role("button", name="Add").click()
        await expect(dialog).to_contain_text("Write the number with a plus and the country code")
        await dialog.get_by_label("Number").fill("+1 (425) 555-0111")
        await dialog.get_by_label("Returns").check()
        await dialog.get_by_label("Number").press("Enter")
        await expect(toasts).to_contain_text("Added. Test it, so you know that it works.")
        await expect(phones).to_contain_text(f"Number{ADELE}Rings forReturns")
        await expect(phones.locator(".tag")).to_have_text(["Not tried yet"])
        await expect(phones.get_by_role("button", name="Add a number")).to_be_focused()

        await phones.get_by_role("button", name="Test Adele Vance's phone").click()
        await dialog.get_by_role("button", name="Call").click()
        adele = await twilio.rings()
        await expect(dialog.locator("p[role=status]")).to_contain_text(f"Calling {ADELE}.")
        await takes_it(adele)
        await expect(toasts).to_contain_text("Adele Vance's phone works.")
        await expect(phones.locator(".tag")).to_have_text(["Works"])
        await expect(phones).to_contain_text("They pressed 1.")

        await add(center, "Diego Siciliani", DIEGO)
        await page.get_by_role("button", name="Refresh").click()
        await expect(phones.locator("li .switch")).to_have_text(["Adele Vance", "Diego Siciliani"])
        await expect(phones).to_contain_text(f"Number{DIEGO}Rings forEvery queue")
        await accessible(page)
        await fits(page)
        await phones.get_by_role("button", name="Move up Diego Siciliani").click()
        await expect(phones.locator("li .switch")).to_have_text(["Diego Siciliani", "Adele Vance"])
        assert [entry["name"] for entry in await listed(center)] == ["Diego Siciliani", "Adele Vance"]
        await phones.get_by_role("switch", name="Diego Siciliani").press("Space")
        await eventually(lambda: not center.center.forwarding.numbers.all()[0]["on"])

        await phones.get_by_role("button", name="Edit Adele Vance's number").click()
        await expect(dialog.get_by_label("Returns")).to_be_checked()
        await dialog.get_by_label("Number").fill(DIEGO)
        await dialog.get_by_role("button", name="Save").click()
        await expect(dialog).to_contain_text("That number is in the list already, for Diego Siciliani.")
        await dialog.get_by_label("Number").fill("+44 20 7946 0123")
        await dialog.get_by_label("Returns").uncheck()
        await dialog.get_by_role("button", name="Save").click()
        await expect(phones).to_contain_text("Number+442079460123Rings forEvery queue")
        await expect(phones.locator(".tag")).to_have_text(["Not tried yet", "Not tried yet"])

        await phones.get_by_role("button", name="Remove Adele Vance's number").click()
        await dialog.get_by_role("button", name="Remove it").click()
        await expect(phones.locator("li .switch")).to_have_text(["Diego Siciliani"])
        await expect(phones.get_by_role("switch", name="Diego Siciliani")).not_to_be_checked()


async def test_a_test_says_why_it_did_not_work(browser):
    async with by_number() as (center, twilio), someone(browser, ALLAN, expected="409") as page:
        await add(center)
        phones, dialog = page.locator("#phones"), page.get_by_role("dialog")
        twilio.refuses = (400, 21215)
        await page.goto(f"{center.base}/admin")
        await phones.get_by_role("button", name="Test Adele Vance's phone").click()
        await dialog.get_by_role("button", name="Call").click()
        await expect(dialog).to_contain_text("You can allow it in the Twilio Console, in the Geo permissions")
        await expect(phones.locator(".tag")).to_have_text(["Doesn't work"])
        await accessible(page)
        assert await too_wide(page) == []

        twilio.refuses = None
        await dialog.get_by_role("button", name="Call").click()
        await (await twilio.rings()).ends("no-answer")
        await expect(dialog).to_contain_text("Nobody picked up.")
        await expect(phones.locator(".tag")).to_have_text(["Not taken"])
        await fits(page)

        await waits(center)
        await twilio.rings(2)
        await dialog.get_by_role("button", name="Call").click()
        await expect(dialog).to_contain_text("Adele Vance's phone is in use for a call right now.")
        await expect(phones.locator(".tag")).to_have_text(["Not taken"])
        assert len(twilio.rang) == 2


async def test_everybody_sees_why_a_phone_does_not_ring_for_a_while(browser, monkeypatch):
    monkeypatch.setattr(dialer, "ENOUGH", 1)
    async with by_number(patience=SOON) as (center, twilio), someone(browser, SAM, viewport=WIDE) as page:
        await add(center)
        caller, _ = await waits(center)
        await (await twilio.rings()).ends("no-answer")
        assert OFFER in await caller.hears()
        await page.goto(f"{center.base}/admin")
        phone = page.locator("#phones li")
        await expect(phone.locator(".tag")).to_have_text(["Paused"])
        await expect(phone).to_contain_text("nobody pressed 1")
        await accessible(page)
        await fits(page)
        await page.goto(f"{center.base}/supervisor")
        await page.locator("#calls button").click()
        await expect(page.locator("#happened")).to_contain_text("It has rung too often for nothing")


async def test_a_supervisor_turns_off_whoever_has_left(browser):
    async with by_number() as (center, _), someone(browser, SAM, viewport=WIDE, expected="503|404") as page:
        await add(center)
        await page.goto(f"{center.base}/supervisor")
        page = await follow(page, page.get_by_role("link", name="Whose phones ring for callers"))
        phones = page.locator("#phones")
        await expect(phones).to_contain_text("Turn off whoever isn't available.")
        assert await on_top(page.locator("#forwarding h2"))
        assert ADELE not in await page.content()
        await expect(phones.get_by_role("button")).to_have_count(0)
        switch = phones.get_by_role("switch", name="Adele Vance")
        await switch.uncheck()
        await eventually(lambda: not center.center.forwarding.numbers.ready("care"))
        await accessible(page)
        await fits(page)

        [entry] = await listed(center)
        await center.ask(ALLAN, "POST", f"/api/admin/phone/numbers/{entry['id']}/delete")
        await switch.click()
        await expect(page.locator("#toasts")).to_contain_text("That number isn't in the list anymore.")
        await expect(phones).to_contain_text("An admin can add their numbers.")


async def test_without_a_key_from_twilio_the_page_says_what_it_takes(browser):
    async with running() as center:
        for user in (ALLAN, SAM):
            async with someone(browser, user) as page:
                await page.goto(f"{center.base}/admin")
                await expect(page.locator("#phones")).to_contain_text("docs/forwarding.md explains how to set it up.")
                await expect(page.locator("#phones").get_by_role("button")).to_have_count(0)
        async with someone(browser, SAM) as page:
            await page.goto(f"{center.base}/supervisor")
            await expect(page.locator("#everything a")).to_be_visible()
            await expect(page.get_by_role("link", name="Whose phones ring for callers")).to_have_count(0)


async def test_the_assistants_page_says_whose_phones_ring(browser):
    async with by_number() as (center, _), someone(browser, SAM) as page:
        await add(center, queues=("returns",))
        await add(center, "Diego Siciliani", DIEGO)
        await page.goto(f"{center.base}/assistant")
        teams = page.locator("#taking-over > *")
        await expect(teams.filter(has_text="Returns")).to_contain_text(
            "Phones that ring: Adele Vance and Diego Siciliani.")
        await expect(teams.filter(has_text="Customer care").first).to_contain_text(
            "Phones that ring: Diego Siciliani.")


# ---- while a phone rings ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_everybody_sees_whose_phone_rings_and_who_took_the_call(browser, scheme):
    async with (by_number(patience=SOON) as (center, twilio), someone(browser, KIM, color_scheme=scheme) as desk,
                someone(browser, SAM, color_scheme=scheme) as board):
        await both(center)
        caller, _ = await waits(center)
        await twilio.rings()
        await desk.goto(f"{center.base}/desk")
        await board.goto(f"{center.base}/supervisor")
        ticket, live = desk.locator(".ticket"), board.locator("#live")
        await expect(ticket).to_contain_text("Ringing: Adele Vance")
        await expect(live).to_contain_text("Ringing: Adele Vance")
        for page in (desk, board):
            await accessible(page)
            await fits(page)

        await twilio.rang[0].ends("no-answer")
        await expect(ticket).to_contain_text("Ringing: Diego Siciliani")
        await expect(live).to_contain_text("Ringing: Diego Siciliani")
        await takes_it(await twilio.rings(2))
        await expect(ticket).not_to_contain_text("Ringing")
        await expect(live).not_to_contain_text("Ringing")
        await expect(live.locator(".tag")).to_have_text(["With Diego Siciliani"])

        await ticket.click()
        await expect(desk.locator("#conversation")).to_contain_text(
            "Diego Siciliani answered this call on the phone.")
        await expect(desk.locator("#history, #steps, #conversation").first).to_be_visible()
        await accessible(desk)
        await desk.get_by_role("button", name="I picked up").click()
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        await caller.until("status", stage="associate", associate=KIM.name, on_the_line=True)
        assert not twilio.rang[1].stopped, "they keep talking on that phone"
        await say(desk, "It's order SO-46002")
        await caller.until("caption", speaker="associate", text="It's order SO-46002")


async def test_the_desk_knows_who_took_a_call_that_is_not_finished(browser):
    async with by_number() as (center, twilio), someone(browser, KIM) as desk:
        await add(center)
        caller = await center.call()
        await caller.hears()
        await caller.verify("AW-20981", "730264")
        await caller.says("I'd like to cancel SO-48102.")
        await caller.says("Yes, please.")
        await takes_it(await twilio.rings())
        await caller.until("status", stage="associate", associate="Adele Vance")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#conversation")).to_contain_text("Adele Vance answered this call on the phone.")
        await caller.send("hang_up")
        await expect(desk.locator("#conversation")).to_contain_text(
            "Adele Vance answered this call on the phone, and one of the requests is still open.")
        await expect(desk.locator("#conversation")).to_contain_text("If not, ask them before you call.")


async def test_an_associate_can_still_talk_to_a_caller_who_wants_to_be_called_back(browser):
    """As long as they're talking to the assistant, nobody has to call them."""
    async with by_number(patience=SOON) as (center, twilio), someone(browser, KIM) as desk:
        await add(center)
        caller, _ = await waits(center)
        await (await twilio.rings()).ends("no-answer")
        assert OFFER in await caller.hears()
        await caller.says("Yes, please.")
        await caller.says("425 555 0100")
        await take_call(desk, center.base)
        await caller.until("status", stage="associate", associate=KIM.name)
        assert len(twilio.rang) == 1


async def test_a_caller_who_wants_to_be_called_back_goes_on_with_the_assistant(browser, tmp_path):
    async with (voice_service(tmp_path, TONE) as (service, backend), someone(browser) as page,
                by_number(backend=backend, gate=gate(), speaks=True, patience=SOON) as (center, twilio)):
        service.tools_at = center.base
        await add(center)
        captions, state = page.locator(".captions"), page.locator("#state")
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(captions).to_contain_text("AI assistant")
        await page.get_by_role("button", name="Talk to a person").click()
        await expect(state).to_have_text("An associate is on the way")
        await expect(page.locator("#person")).to_be_hidden()
        await (await twilio.rings(seconds=15)).ends("no-answer")
        await expect(captions).to_contain_text("Would you like us to call you back")
        await say(page, "Yes, please.")
        await expect(captions).to_contain_text("What's the best number?")
        await say(page, "425 555 0100")
        await expect(captions).to_contain_text("will call you back")
        await expect(state).to_have_text("Listening")
        await expect(page.locator("#person")).to_be_visible()
        await say(page, "What's your return policy?")
        await expect(captions).to_contain_text("within 30 days")
        await asyncio.sleep(0.5)
        assert len(twilio.rang) == 1
