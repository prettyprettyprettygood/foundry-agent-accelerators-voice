"""An associate's phone, the way the desk shows it in a real browser. test_phone_handoff.py has the calls themselves."""

from __future__ import annotations

import pytest
from browsing import SLOW_MICROPHONE, TONE, accessible, say, someone, take_call, until, use_phone
from conftest import KIM
from exchange import Exchange, waits
from playwright.async_api import Page, expect
from running import eventually, running
from stand_in import gate, voice_service

from core.phones import BUSY, HUNG_UP, LOST


async def on_the_phone(desk: Page, base: str, phones: Exchange) -> None:
    """Takes the first call in the queue."""
    await desk.goto(f"{base}/desk")
    await use_phone(desk)
    await desk.locator(".ticket").first.click()
    await desk.get_by_role("button", name="Take this call").click()
    await phones.picked_up()
    await expect(desk.locator("#caller")).to_contain_text("On your phone")


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_an_associate_takes_a_call_on_their_phone_and_goes_on_at_the_desk(browser, scheme):
    phones = Exchange()
    async with (running(phones=phones) as center,
                someone(browser, KIM, script=SLOW_MICROPHONE, expected="422", color_scheme=scheme) as desk):
        caller, _ = await waits(center)
        mine, who, conversation = (desk.locator(f"#{name}") for name in ("phone", "caller", "conversation"))
        dialog, microphone = desk.get_by_role("dialog"), desk.locator("#microphone")
        await desk.goto(f"{center.base}/desk")
        await use_phone(desk, "kim@elsewhere.example.com")
        await expect(dialog).to_contain_text("Your phone needs an address at sip.example.com.")
        await accessible(desk)
        await dialog.get_by_role("button", name="Cancel").click()
        await expect(mine).to_have_attribute("aria-pressed", "false")
        await use_phone(desk)
        await expect(mine).to_have_attribute("aria-pressed", "true")

        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await phones.rings()
        await expect(who).to_contain_text("Ringing your phone")
        await expect(conversation).to_contain_text("Ava stays with the caller until you pick up.")
        await accessible(desk)
        await phones.picked_up()
        await expect(who).to_contain_text("On your phone")
        await expect(conversation).to_contain_text("The caller can also read what you type here.")
        assert await desk.evaluate("live()") == 0, "the phone has a microphone"
        await say(desk, "It's order SO-46002")
        await caller.until("caption", speaker="associate", text="It's order SO-46002")
        await accessible(desk)

        await expect(microphone).to_have_text("Talk here instead")
        await microphone.click()
        await expect(microphone).to_have_text("Mute")
        assert phones.stopped == {1}
        assert await caller.audio()
        await desk.get_by_role("button", name="Move to my phone").click()
        await phones.rings(2)
        await desk.get_by_role("button", name="Stop ringing").click()
        await desk.get_by_role("button", name="Move to my phone").click()
        assert phones.stopped == {1, 2}
        await expect(microphone).to_have_text("Mute")
        await phones.picked_up(3)
        await expect(microphone).to_have_text("Talk here instead")
        assert await desk.evaluate("live()") == 0

        phones.over(3, LOST)
        await expect(conversation).to_contain_text("The connection to your phone was lost. Turn on the sound here")
        await expect(microphone).to_have_text("Turn on sound")
        await mine.click()
        await expect(desk.get_by_role("button", name="Move to my phone")).to_be_hidden()


async def test_the_caller_stays_with_the_assistant_until_somebody_picks_up(browser):
    """All of it with the keyboard, which never loses its place."""
    phones = Exchange()
    async with running(phones=phones) as center, someone(browser, KIM, expected="409") as desk:
        caller, _ = await waits(center)
        take, stop = (desk.get_by_role("button", name=name) for name in ("Take this call", "Stop ringing"))
        toasts = desk.locator("#toasts")
        await desk.goto(f"{center.base}/desk")
        await use_phone(desk)
        await desk.locator(".ticket").click()
        await take.focus()
        await desk.keyboard.press("Enter")
        await phones.rings()
        await expect(stop).to_be_focused()
        await desk.keyboard.press("Enter")
        await expect(take).to_be_focused()
        assert phones.stopped == {1}
        await expect(toasts).to_be_empty()

        await desk.keyboard.press("Enter")
        await phones.rings(2)
        phones.over(2, BUSY)
        await expect(toasts).to_have_text("Your phone is busy.")
        await expect(take).to_be_focused()
        assert "within 30 days" in await caller.says("What's your return policy?")


async def test_a_phone_only_rings_for_one_caller(browser):
    phones = Exchange()
    async with running(phones=phones) as center, someone(browser, KIM) as desk:
        await waits(center)
        await waits(center, "198.51.100.8")
        await desk.goto(f"{center.base}/desk")
        await use_phone(desk)
        for number, ticket in ((1, desk.locator(".ticket").first), (2, desk.locator(".ticket").last)):
            await ticket.click()
            await desk.get_by_role("button", name="Take this call").click()
            await phones.rings(number)
        await eventually(lambda: phones.stopped == {1})
        await expect(desk.locator("#caller")).to_contain_text("Ringing your phone")
        await phones.picked_up(2)
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        await expect(desk.locator(".ticket").first).to_contain_text("On the line")
        await expect(desk.locator("#toasts")).to_be_empty()


async def test_the_phone_keeps_the_caller_while_the_page_loads_again(browser):
    phones = Exchange()
    async with running(phones=phones) as center, someone(browser, KIM) as desk:
        await waits(center)
        await on_the_phone(desk, center.base, phones)
        await desk.reload()
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        await expect(desk.locator("#phone")).to_have_attribute("title", "Your phone: kim@sip.example.com")
        phones.over(1, HUNG_UP)
        await expect(desk.locator("#conversation")).to_contain_text("You hung up. Finish this ticket when you're done.")
        await expect(desk.locator("#caller")).not_to_contain_text("On your phone")
        await desk.get_by_role("button", name="Finish").click()
        await expect(desk.get_by_role("dialog").get_by_label("How did it end?")).not_to_contain_text("on the phone")


async def test_no_microphone_stays_on_when_the_caller_leaves(browser):
    """The browser may still ask for permission when the call ends."""
    phones = Exchange()
    async with running(phones=phones) as center, someone(browser, KIM, script=SLOW_MICROPHONE) as desk:
        caller, _ = await waits(center)
        await on_the_phone(desk, center.base, phones)
        await desk.locator("#microphone").click()
        await until(desk, "live()", lambda count: count == 1)
        await caller.send("hang_up")
        await expect(desk.locator("#conversation")).to_contain_text("Finish this ticket when you're done.")
        await until(desk, "live()", lambda count: count == 0)


async def test_without_a_microphone_here_they_stay_on_the_phone(browser):
    phones = Exchange()
    none = """navigator.mediaDevices.getUserMedia = async () => { throw new DOMException("", "NotFoundError"); };"""
    async with running(phones=phones) as center, someone(browser, KIM, script=none) as desk:
        await waits(center)
        await on_the_phone(desk, center.base, phones)
        await desk.locator("#microphone").click()
        await expect(desk.locator("#toasts")).to_contain_text("No microphone was found.")
        await expect(desk.locator("#microphone")).to_have_text("Talk here instead")
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        assert not phones.stopped


async def test_whoever_answers_a_shared_phone_says_who_they_are(browser, tmp_path):
    phones = Exchange(shared="sip:queue@pbx.example.com")
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(backend=backend, gate=gate(), speaks=True, phones=phones) as center,
                someone(browser) as caller, someone(browser, KIM) as desk):
        service.tools_at = center.base
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Start call").click()
        await say(caller, "I'd like to speak to a person")
        await phones.picked_up(seconds=15)  # once the assistant has said that somebody is on the way
        await expect(caller.locator("#state")).to_have_text("You're talking with an associate")
        await expect(caller.locator(".captions")).to_contain_text("An associate joined the call.")

        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket", has_text="Phone line").click()
        await expect(desk.locator("#conversation")).to_contain_text("If that was you, press “I picked up”")
        await accessible(desk)
        await desk.get_by_role("button", name="I picked up").click()
        await expect(desk.locator("#caller")).to_contain_text("On your phone")
        await expect(caller.locator("#state")).to_have_text("You're talking with Kim Akers")
        assert not phones.stopped


async def test_a_click_on_take_this_call_never_says_that_they_picked_up(browser):
    """A colleague can answer the shared phone right before the click."""
    phones = Exchange(shared="sip:queue@pbx.example.com")
    async with running(phones=phones) as center, someone(browser, KIM) as desk:
        await waits(center)
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        place = await desk.get_by_role("button", name="Take this call").bounding_box()
        await phones.picked_up()
        await expect(desk.get_by_role("button", name="I picked up")).to_be_visible()
        await desk.mouse.click(place["x"] + place["width"] / 2, place["y"] + place["height"] / 2)
        await desk.wait_for_timeout(500)
        ticket, = await center.ask(KIM, "GET", "/api/desk/queue")
        assert ticket["claimed_by"]["name"] == "Phone line"


async def test_the_desk_does_not_pretend_to_know_how_the_shared_phone_helped(browser):
    phones = Exchange(shared="sip:queue@pbx.example.com")
    async with running(phones=phones) as center, someone(browser, KIM) as desk:
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await phones.picked_up()
        await caller.until("status", stage="associate", on_the_line=True)
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await caller.send("hang_up")
        await expect(desk.locator("#count")).to_have_text("1 to call back")
        await expect(desk.locator("#conversation")).to_contain_text("If that was you, take this one and finish it.")
        await accessible(desk)
        await desk.get_by_role("button", name="Take this one").click()
        await expect(desk.locator("#conversation")).to_contain_text("The caller isn't on the line.")


async def test_a_desk_without_phones_does_not_mention_them(browser):
    async with running() as center, someone(browser, KIM) as desk:
        await waits(center)
        await take_call(desk, center.base)
        await expect(desk.locator("#phone")).to_be_hidden()
