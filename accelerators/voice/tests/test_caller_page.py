"""The caller's page in a real browser, with sound. axe-core checks every state of it.

Run `playwright install chromium` once. Without it these tests are skipped, except on CI.
"""

from __future__ import annotations

import array
import asyncio
import base64
import json
import re
from functools import partial

import pytest
from browsing import (
    DEVICE,
    LISTEN,
    SAMPLE,
    SLOW_CONNECTION,
    SLOW_MICROPHONE,
    TONE,
    VOICE,
    accessible,
    say,
    someone,
    too_wide,
    until,
)
from conftest import KIM, SAM
from playwright.async_api import expect
from running import eventually, running
from stand_in import gate, voice_service

from core.links.simulator import Simulator
from core.people import User


def loudest(pcm: bytes) -> int:
    return max(map(abs, array.array("h", pcm)), default=0)


def microphone(service) -> list[bytes]:
    """What the voice service has heard so far."""
    return [base64.b64decode(e["audio"]) for e in service.received if e["type"] == "input_audio_buffer.append"]


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_caller_cancels_an_order(browser, scheme):
    async with running(sign_in="none") as center, someone(browser, color_scheme=scheme) as page:
        await page.goto(center.base)
        await expect(page.locator("#disclosure")).to_contain_text("AI assistant, not a person")
        await accessible(page)
        await page.get_by_role("button", name="Start call").click()
        suggested = page.get_by_role("button", name="My account number is")
        await expect(suggested).to_be_visible()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await expect(page.locator("#code")).to_be_focused()
        await accessible(page)

        await page.get_by_role("button", name=SAMPLE[0], exact=True).click()
        await page.keyboard.type(SAMPLE[1:])
        await page.keyboard.press("Enter")
        await expect(page.locator(".card.ask")).to_contain_text("Should I go ahead?")
        await accessible(page)
        await page.get_by_role("button", name="Yes, go ahead").click()
        await expect(page.locator(".receipt")).to_contain_text("SO-48215, reference")
        await expect(page.locator("#behind")).to_be_hidden()  # the page is a caller's until somebody asks for more
        await page.get_by_role("button", name="Behind the call").click()
        await expect(page.locator("#steps")).to_contain_text("Done: Cancel order", use_inner_text=True)
        await expect(page.locator("#chips")).to_be_visible()
        await expect(suggested).to_have_count(0)
        assert SAMPLE not in await page.inner_text("body")

        await page.get_by_role("button", name="Hang up").click()
        await expect(page.locator("#ended .receipt")).to_be_visible()
        await accessible(page)


@pytest.mark.parametrize(("speaks", "settings", "says"), [
    (False, {}, "The call isn't recorded."),
    (False, {"transcript_days": 7}, "what is said is kept in writing."),
    (True, {}, "what is said is kept in writing."),  # Foundry's traces contain it, whatever the settings say
    (True, {"scores_calls": True}, "in writing. Later, an AI model can read it to judge how well we helped you."),
    (False, {"remembers_callers": True}, "Once you've proved who you are, Ava sees what you called about before."),
])
async def test_the_page_says_what_stays_of_a_call(browser, speaks, settings, says):
    settings = {"remembers_callers": False, **settings}
    async with running(sign_in="none", speaks=speaks, gate=gate(), **settings) as center, someone(browser) as page:
        await page.goto(center.base)
        await expect(page.locator("#disclosure")).to_have_text(re.compile(rf"{re.escape(says)}$"))


@pytest.mark.parametrize("rate", [48_000, 24_000, 16_000])  # Bluetooth headsets have less in a call than for music
async def test_sound_goes_both_ways_and_stops_when_the_caller_talks(browser, tmp_path, rate):
    """Measured at the speaker and at the voice service, not by what the page says about itself."""
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN + DEVICE.replace("RATE", str(rate))) as page):
        service.tools_at = center.base

        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await until(page, "volume()", lambda level: level > 0.1)
        await eventually(lambda: loudest(b"".join(microphone(service))) > 1000)

        await service.emit("input_audio_buffer.speech_started", item_id="item_1", audio_start_ms=0)
        await until(page, "volume()", lambda level: level < 0.001, seconds=0.5)
        await expect(page.locator("#state")).to_have_text("Listening")

        await page.get_by_role("button", name="Mute").click()
        await expect(page.locator("#state")).to_have_text("You're muted")
        await asyncio.sleep(0.3)
        heard = len(microphone(service))
        await eventually(lambda: len(microphone(service)) > heard + 60)
        assert loudest(b"".join(microphone(service)[heard:])) == 0, "the line stays open, but nobody hears anything"


@pytest.mark.parametrize("begins_by_typing", [False, True])
async def test_a_spoken_yes_counts_once_the_page_has_played_the_question(browser, tmp_path, begins_by_typing):
    """Someone who begins by typing gets the first seconds of sound before their page has a speaker for it."""
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN + SLOW_CONNECTION) as page):
        service.tools_at = center.base
        await page.goto(center.base)
        await page.get_by_role("button", name="Type instead" if begins_by_typing else "Start call").click()
        await expect(page.locator(".captions")).to_contain_text("AI assistant")
        if begins_by_typing:
            await page.get_by_role("button", name="Turn on microphone").click()
        await page.get_by_role("button", name="Mute").wait_for()
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE)
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator(".captions")).to_contain_text("You're verified")  # or the question waits behind it

        await service.caller_says("Please cancel order SO-48215")
        questions = page.locator(".captions").get_by_text("Should I go ahead?")
        await expect(questions).to_have_count(1)
        await service.caller_says("Yes, please.")
        await expect(page.locator("#steps")).to_contain_text("answered before hearing all of it")
        await expect(questions).to_have_count(2)
        await until(page, "volume()", lambda level: level > 0.1)
        await until(page, "volume()", lambda level: level < 0.001, seconds=15)
        await service.caller_says("Yes, please.")
        await expect(page.locator(".receipt")).to_contain_text("SO-48215")


@pytest.mark.parametrize("arrives_while_they_type", [False, True])
async def test_a_typed_yes_counts_if_the_question_was_there_when_they_began(browser, arrives_while_they_type):
    """Our question is stuck on the way. It's not what they answer, even if it arrives just before they press Enter."""
    stuck, waiting, sockets = False, [], []

    def connect(socket):
        sockets.append(socket)
        socket.connect_to_server().on_message(lambda message: (waiting.append if stuck else socket.send)(message))

    async with running(sign_in="none") as center, someone(browser) as page:
        await page.route_web_socket("**/ws/call", connect)
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE)
        stuck = True
        await page.get_by_role("button", name="Submit").click()
        await eventually(lambda: any("Should I go ahead?" in m and '"final": true' in m for m in waiting))
        await page.fill("#message", "Yes, please.")
        if not arrives_while_they_type:
            await page.press("#message", "Enter")
            await eventually(lambda: any('"speaker": "caller"' in m for m in waiting))

        stuck = False
        for message in waiting:
            sockets[0].send(message)
        questions = page.locator(".captions").get_by_text("Should I go ahead?")
        if arrives_while_they_type:
            await expect(questions).to_have_count(1)
            await page.press("#message", "Enter")
        await expect(questions).to_have_count(2)
        await expect(page.locator(".receipt")).to_have_count(0)
        await say(page, "Yes, please.")
        await expect(page.locator(".receipt")).to_contain_text("SO-48215")


async def test_a_click_meant_for_something_else_agrees_to_nothing(browser):
    """The button for yes appears where the sample sentences were."""
    async with running(sign_in="none") as center, someone(browser) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE)
        await page.evaluate("""() => new MutationObserver((_, watch) => {
            const yes = document.querySelector(".card.ask .primary");
            if (!yes) return;
            watch.disconnect();
            yes.focus();
            yes.click();
          }).observe(document.body, { childList: true, subtree: true })""")
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator(".card.ask")).to_contain_text("Should I go ahead?")
        yes = page.get_by_role("button", name="Yes, go ahead")
        await expect(yes).to_be_focused()  # nobody who uses the keyboard loses their place
        await page.wait_for_timeout(300)  # longer than it takes to cancel an order
        await expect(page.locator(".receipt")).to_have_count(0)
        await yes.click()
        await expect(page.locator(".receipt")).to_contain_text("SO-48215")


async def test_nobody_seems_to_be_talking_after_the_assistant_is_gone(browser, tmp_path):
    async with (voice_service(tmp_path) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser) as page):
        service.tools_at, here = center.base, {"response_id": "r9", "item_id": "a9"}
        await page.goto(center.base)
        await page.get_by_role("button", name="Type instead").click()
        await expect(page.locator(".captions")).to_contain_text("AI assistant")
        await service.emit("response.created", response={"id": "r9"})
        await service.emit("response.output_audio_transcript.delta", **here, delta="Your order ships on")
        await expect(page.locator("#state")).to_have_text("Ava is speaking")
        await service.link.close()
        await expect(page.locator("#state")).to_have_text("An associate is on the way")
        await expect(page.locator(".captions")).to_contain_text("Your order ships on (interrupted)")


@pytest.mark.parametrize("talks", [True, False])
async def test_callers_who_listen_also_hear_what_went_wrong(browser, tmp_path, talks):
    """They may have the phone at their ear, and nobody is left on the line to tell them."""
    async with (voice_service(tmp_path, TONE) as (service, backend), someone(browser, script=VOICE) as page):
        async with running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center:
            service.tools_at = center.base
            await page.goto(center.base)
            await page.get_by_role("button", name="Start call" if talks else "Type instead").click()
            await expect(page.locator(".captions")).to_contain_text("AI assistant")
            await service.link.close()
            await expect(page.locator(".captions")).to_contain_text("We lost our assistant. Please stay on the line")
            await page.wait_for_timeout(200)
        await expect(page.locator("#ended")).to_contain_text("The connection was lost.")
        await page.wait_for_timeout(200)
        lost = ["We lost our assistant. Please stay on the line while we get an associate.", "The connection was lost."]
        assert await page.evaluate("said") == (lost if talks else [])


async def test_a_dead_audio_device_does_not_stop_the_call(browser, tmp_path):
    stuck = "Object.defineProperty(AudioContext.prototype, 'currentTime', { get: () => 0.01 })"
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=stuck) as page):
        service.tools_at = center.base
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(page.locator("#toasts")).to_contain_text("so the call goes on in writing")
        await expect(page.locator("#state")).to_have_text("Your turn")
        await say(page, "What's your return policy?")
        await expect(page.locator(".captions")).to_contain_text("within 30 days")


async def test_every_microphone_is_off_after_the_call(browser, tmp_path):
    """While the browser asks for permission, people click again or hang up."""
    async with (voice_service(tmp_path) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=SLOW_MICROPHONE) as page):
        service.tools_at = center.base
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await page.get_by_role("button", name="Turn on microphone").click()
        await page.get_by_role("button", name="Mute").wait_for()
        assert await page.evaluate("live()") == 1
        await page.get_by_role("button", name="Hang up").click()
        await until(page, "live()", lambda count: count == 0)
        await page.get_by_role("button", name="Call again").click()
        await until(page, "live()", lambda count: count == 1)
        await page.get_by_role("button", name="Hang up").click()
        await until(page, "live()", lambda count: count == 0)


async def test_someone_who_types_still_hears_the_associate(browser, tmp_path):
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN) as caller,
                someone(browser, KIM, script=SLOW_MICROPHONE) as desk):
        service.tools_at = center.base
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Type instead").click()
        await say(caller, "I'd like to speak to a person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(desk.locator("#microphone")).to_have_text("Turn on microphone")
        await expect(desk.locator("#microphone")).to_have_text("Mute")
        await until(caller, "volume()", lambda level: level > 0.01)
        await desk.evaluate("unplug()")
        await expect(desk.locator("#toasts")).to_contain_text("The microphone was disconnected.")
        await expect(desk.locator("#microphone")).to_have_text("Turn on microphone")

        conversation, read_aloud = desk.locator("#conversation"), desk.locator("#conversation .unseen")
        await expect(conversation).to_contain_text("They can hear you, but they'll write.")
        await say(caller, "The boots are too small")
        await expect(read_aloud).to_contain_text("Caller: The boots are too small")
        await expect(read_aloud).not_to_contain_text("speak to a person")  # that was before
        await caller.get_by_role("button", name="Turn on microphone").click()
        await expect(conversation).to_contain_text("so you can talk")


async def test_an_impatient_caller_is_heard_once_and_can_try_again(browser, monkeypatch):
    async with running(sign_in="none") as center, someone(browser) as page:
        actions, sent = center.engine.actions, []

        def fails_once(*_):
            monkeypatch.undo()
            raise ConnectionError("The storage account doesn't answer.")

        monkeypatch.setattr(actions, "confirm_on_screen", fails_once)
        page.on("websocket", lambda s: s.on("framesent", lambda message: sent.append(json.loads(message)["type"])))
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await expect(page.locator("#code")).to_be_focused()
        await page.keyboard.insert_text(f"{SAMPLE[:3]}-{SAMPLE[3:]}")  # pasted
        await page.get_by_role("button", name="Submit").click()
        await page.get_by_role("button", name="Yes, go ahead").click()
        await expect(page.locator(".captions")).to_contain_text("That didn't work. Please try again.")
        await page.get_by_role("button", name="Yes, go ahead").click()
        await expect(page.locator(".receipt")).to_contain_text("SO-48215")
        await page.get_by_role("button", name="Talk to a person").dblclick()
        await expect(page.locator("#state")).to_have_text(re.compile("associate|person"))
        assert sent.count("person") == 1

        await page.get_by_role("button", name="Hang up").click()
        await page.get_by_role("button", name="Call again").dblclick()
        await say(page, "AW-10427")
        for _ in range(2):
            await page.locator("#code").fill("111111")
            await page.get_by_role("button", name="Submit").click()
            await expect(page.locator("#code")).to_have_value("")  # the answer is here
            await expect(page.locator("#keypad-problem")).to_contain_text("didn't match")
        await page.get_by_role("button", name="I don't have it").dblclick()
        await expect(page.locator("#code")).to_be_hidden()
        assert sent.count("code") == 3, "the same wrong code again is a new attempt"
        assert sent.count("keypad_cancel") == 1 and sent.count("person") == 1
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE[:4])
        await page.get_by_role("button", name="Hang up").click()
        await expect(page.locator("#code")).to_have_value("")


async def test_a_demo_helps_with_a_number_it_doesnt_know(browser):
    """The first person who tried it out made up a number, and then guessed codes."""
    async with running(sign_in="none") as center, someone(browser) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await say(page, "AW-99999")
        instead = page.get_by_role("button", name="Say AW-10427 instead")
        await expect(page.locator("form.card")).to_contain_text("This demo doesn't know that number.")
        await page.locator("#code").fill("111111")
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator("#keypad-problem")).to_contain_text("didn't match")
        await accessible(page)
        await instead.dblclick()
        await expect(page.locator("form.card")).to_contain_text("For account AW-10427")
        await expect(page.locator("form.card")).not_to_contain_text("doesn't know")
        await expect(page.locator("#code")).to_be_focused()
        await page.get_by_role("button", name=f"Fill in the sample code {SAMPLE}").click()
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator("form.card")).to_be_hidden()
        call = center.engine.calls.since(1)[0]
        assert call["account"] == "AW-10427"
        assert await page.locator(".captions").get_by_text("My account number is AW-10427").count() == 1


async def test_a_page_that_hears_everything_again_stays_as_it_is(browser):
    """After a hiccup, the call center says once more how things stand."""
    async with running(sign_in="none") as center, someone(browser) as page:
        heard = []
        page.on("websocket", lambda s: s.on("framereceived", lambda message: heard.append(message)))

        async def again(kind: str) -> None:
            before, call = len(heard), center.engine.calls.since(1)[0]
            center.center.board.services.hub.publish({"type": "look_again", "call_id": call["id"]})
            await eventually(lambda: any(isinstance(m, str) and json.loads(m)["type"] == kind for m in heard[before:]))

        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE[:4])
        await again("keypad")
        await page.keyboard.type(SAMPLE[4:])
        await expect(page.locator("#code")).to_have_value(SAMPLE)
        await page.get_by_role("button", name="Submit").click()

        yes = page.get_by_role("button", name="Yes, go ahead")
        await yes.focus()
        await again("proposal")
        await expect(yes).to_be_focused()
        await expect(yes).to_be_enabled()
        await yes.press("Enter")
        await expect(page.locator(".receipt")).to_have_count(1)

        center.center.desk.change_settings(SAM, {"ai_actions": False})
        await say(page, "I'd like to return the rain jacket, it doesn't fit")
        note = page.locator(".captions").get_by_text("An associate has to approve this")
        await expect(note).to_have_count(1)
        await again("proposal")
        await again("proposal")
        await expect(note).to_have_count(1)
        await expect(page.locator(".receipt")).to_have_count(1)


async def test_the_keyboard_never_loses_its_place(browser):
    async with running(sign_in="none") as center, someone(browser) as page:
        await page.goto(center.base)
        for button, next_place in (("Start call", "#message"), ("Cancel my helmet order", "#message"),
                                   ("Talk to a person", "#message"), ("Hang up", "#state"), ("Back", "#start")):
            await page.get_by_role("button", name=button).press("Enter")
            await expect(page.locator(next_place)).to_be_focused()


async def test_a_key_that_is_held_down_counts_once(browser, tmp_path):
    async with (voice_service(tmp_path) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser) as page):
        service.tools_at, mute = center.base, page.get_by_role("button", name="Mute", exact=True)
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").focus()
        await page.keyboard.down("Enter")
        await expect(mute).to_be_focused()
        await page.keyboard.down("Enter")
        await page.wait_for_timeout(300)
        await expect(mute).to_be_visible()
        await page.keyboard.up("Enter")
        await page.keyboard.press("Enter")
        await expect(mute).to_have_count(0)


async def test_what_the_caller_cut_off_is_not_read_aloud(browser):
    async with (running(sign_in="none", backend=partial(Simulator, pace=0.03)) as center,
                someone(browser, script=VOICE) as page):
        await page.goto(center.base)
        await page.get_by_label("Read replies aloud").check()
        await page.get_by_role("button", name="Start call").click()
        await until(page, "said.length", lambda sentences: sentences == 1)
        await say(page, "What's your return policy?")
        await expect(page.locator(".captions")).to_contain_text("(interrupted)")
        await until(page, "said.length", lambda sentences: sentences > 1)
        greeting, answer, *_ = await page.evaluate("said")
        assert greeting == "Hi, this is Ava, the Adventure Works AI assistant." and "30 days" in answer


async def test_the_page_calls_the_number_what_the_assistant_calls_it(browser):
    async with running(scenario="card-services", sign_in="none") as center, someone(browser) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(page.get_by_role("button", name="My customer number is WB-61204")).to_be_visible()


async def test_a_caller_whose_sign_in_ended_can_sign_in_again(browser):
    casey = User("casey", "Casey Jensen", frozenset())
    async with (running(caller_access="authenticated") as center,
                someone(browser, casey, expected="401|Authentication failed") as page):
        await page.route("**/.auth/**", lambda route: route.fulfill(body="Sign in"))
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").wait_for()
        await page.context.set_extra_http_headers({})
        await page.get_by_role("button", name="Start call").click()
        await expect(page).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=%2F$"))


async def test_an_answer_that_was_cut_off_can_be_asked_for_again(browser):
    async with running(sign_in="none") as center, someone(browser) as page:
        await page.route("**/api/config", lambda route: route.fulfill(body='{"company": "Adv'), times=1)
        await page.goto(center.base)
        await expect(page.get_by_role("main")).to_contain_text("answer was cut off")
        await page.get_by_role("button", name="Try again").click()
        await expect(page.get_by_role("button", name="Start call")).to_be_visible()


@pytest.mark.parametrize(("width", "height"), [(360, 640), (390, 844), (1024, 768), (1280, 600)])
async def test_nothing_is_cut_off_on_a_small_screen(browser, width, height):
    async def out_of_reach() -> list[str]:
        covered = """() => [...document.querySelectorAll("#start, #hang-up, #person, #send, .card button")]
          .filter((button) => button.checkVisibility()).filter((button) => {
            button.scrollIntoView({ block: "nearest" });
            const { left, top, width, height } = button.getBoundingClientRect();
            return !button.contains(document.elementFromPoint(left + width / 2, top + height / 2));
          }).map((button) => button.id || button.textContent)"""
        return await too_wide(page) + await page.evaluate(covered)

    async with running(sign_in="none") as center, someone(browser, viewport={"width": width, "height": height}) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").wait_for()
        assert await out_of_reach() == []
        await page.get_by_role("button", name="Start call").click()
        await say(page, "W" * 300)
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await expect(page.locator("#code")).to_be_visible()
        assert await out_of_reach() == []
        await page.locator("#code").fill(SAMPLE)
        await page.get_by_role("button", name="Submit").click()
        await page.locator(".card.ask").wait_for()
        assert await out_of_reach() == []


# ---- a connection that breaks ----------------------------------------------------------------------------------------

BROKE = "The connection was lost. We're trying to get you back."


class WayBack:
    """What a page goes through to get back to its call. It can't connect before this is `open`. While it's `slow`, the
    call center's answer is still on its way."""

    def __init__(self):
        self.open = self.slow = False
        self.held, self.page = [], None

    async def connect(self, socket) -> None:
        if not self.open:
            await socket.close(code=1011)
            return

        def answers(message) -> None:
            if socket is self.page:
                (self.held.append if self.slow else socket.send)(message)

        self.page = socket
        socket.connect_to_server().on_message(answers)

    async def breaks(self) -> None:
        """Only the page notices. A proxy in between can keep the other half open for a while."""
        page, self.page = self.page, None
        await page.close(code=1011)

    async def is_answered(self) -> bool:
        return bool(self.held)

    def arrives(self) -> None:
        self.slow = False
        while self.held:
            self.page.send(self.held.pop(0))


async def way_back(page) -> WayBack:
    way = WayBack()
    await page.route_web_socket("**/ws/call/again", way.connect)
    return way


async def test_what_callers_type_is_answered_once_however_often_the_connection_breaks(browser):
    """They type before the page has noticed, while it can't connect, and before the call center has answered it."""
    async with running(sign_in="none") as center, someone(browser, expected="WebSocket connection") as page:
        way, asked = await way_back(page), []
        captions, state, steps = (page.locator(which) for which in (".captions", "#state", "#steps"))

        async def ask() -> None:
            asked.append(f"What's your return policy for {('boots', 'helmets', 'tents', 'skis')[len(asked) % 4]}?")
            await say(page, asked[-1])

        async def time_passes(until) -> None:
            """In this window, time only goes on here, so a slow computer doesn't make a short break a long one."""
            async with asyncio.timeout(10):
                while not await until():
                    await page.clock.run_for(25)
                    await asyncio.sleep(0.025)  # the call center's clock goes on by itself

        async def is_noticed() -> bool:
            return await state.text_content() == "Reconnecting"

        async def is_helped() -> bool:
            return await steps.get_by_text("Looked up the policy").count() == len(asked) and not await is_noticed()

        await page.clock.install()
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(captions).to_contain_text("What can I do for you?")
        await page.clock.pause_at(await page.evaluate("Date.now() / 1000 + 1"))
        await ask()
        await time_passes(is_helped)
        [call] = center.center.board.calls.values()
        for only_the_page_notices in (False, True, False):
            way.open = False
            if only_the_page_notices:
                await way.breaks()
                for _ in range(200):  # what an associate says now is lost, but the call center has counted it
                    call._line.audio(b"\0\0", live=True)
                    await asyncio.sleep(0.001)
            else:
                center.cut("/ws/call")
            await ask()
            await time_passes(is_noticed)
            await ask()
            way.open = way.slow = True
            await time_passes(way.is_answered)
            await ask()
            way.arrives()
            await time_passes(is_helped)
        await page.clock.run_for(3000)
        assert await captions.locator("[data-speaker=caller] p").all_inner_texts() == asked
        await expect(steps.get_by_text("Looked up the policy")).to_have_count(len(asked))
        await expect(steps.get_by_text("The caller's connection broke")).to_have_count(3)
        await expect(captions).not_to_contain_text("onnect")


async def test_a_caller_hears_of_a_longer_break_and_when_we_give_up(browser):
    async with (running(sign_in="none") as center,
                someone(browser, script=VOICE, expected="WebSocket connection") as page):
        way, captions, state = await way_back(page), page.locator(".captions"), page.locator("#state")
        await page.clock.install()
        await page.goto(center.base)
        await page.get_by_label("Read replies aloud").check()
        await page.get_by_role("button", name="Start call").click()
        await expect(captions).to_contain_text("What can I do for you?")

        center.cut("/ws/call")
        await expect(state).to_have_text("Reconnecting")
        await accessible(page)
        await page.clock.fast_forward(2000)
        await expect(captions).to_contain_text(BROKE)
        await until(page, "said.at(-1)", lambda sentence: sentence == BROKE)
        way.open = True
        await expect(captions).to_contain_text("You're connected again.")
        await say(page, "What's your return policy?")
        await expect(captions).to_contain_text("30 days")

        way.open = False
        center.cut("/ws/call")
        await expect(state).to_have_text("Reconnecting")
        await page.clock.fast_forward(31_000)
        await expect(page.locator("#ended")).to_contain_text("The connection was lost.")
        await until(page, "said.at(-1)", lambda sentence: sentence == "The connection was lost.")


async def test_a_dead_connection_is_replaced_and_a_quiet_one_is_not(browser, monkeypatch):
    monkeypatch.setattr("core.line.ALIVE", 0.1)
    async with running(sign_in="none") as center, someone(browser) as page:
        opened, frames = [], []
        page.on("websocket", lambda s: (opened.append(s.url), s.on("framereceived", frames.append)))
        await page.clock.install()
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(page.locator(".captions")).to_contain_text("What can I do for you?")
        for _ in range(5):  # the call center says every three seconds that it's still there
            await page.clock.fast_forward(3500)
            heard = len(frames)
            await eventually(lambda heard=heard: len(frames) > heard)
        assert len(opened) == 1

        monkeypatch.setattr("core.line.ALIVE", 60)
        await asyncio.sleep(0.2)
        await page.clock.fast_forward(9000)
        await eventually(lambda: len(opened) == 2)
        await say(page, "What's your return policy?")
        await expect(page.locator(".captions")).to_contain_text("30 days")


async def test_a_conversation_goes_on_after_a_break(browser, tmp_path):
    """The page has up to three seconds of the assistant's voice in hand, and plays them. The rest follows later."""
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN, expected="WebSocket connection") as page):
        service.tools_at, way, got = center.base, await way_back(page), []
        page.on("websocket", lambda socket: socket.on("framereceived", got.append))
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await until(page, "volume()", lambda level: level > 0.1)
        [call] = center.center.board.calls.values()
        voice = call._conversation._playback

        await eventually(lambda: voice._played and
                         sum(len(frame) for frame in got if isinstance(frame, bytes)) == 2 * voice._sent)
        center.cut("/ws/call")
        await until(page, "volume()", lambda level: level < 0.001)
        assert voice.position < voice.given
        heard, way.open = len(microphone(service)), True
        await until(page, "volume()", lambda level: level > 0.1)
        await eventually(lambda: voice.position == voice.given)
        await eventually(lambda: loudest(b"".join(microphone(service)[heard:])) > 1000)


@pytest.mark.parametrize("leave", ["reload", "close"])
async def test_nobody_waits_for_a_caller_who_leaves_the_page(browser, leave):
    async with running(sign_in="none") as center, someone(browser) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(page.locator(".captions")).to_contain_text("What can I do for you?")
        [call] = center.center.board.calls.values()
        await getattr(page, leave)()
        ended = await eventually(lambda: center.engine.calls.get(call.id).get("ended_because"), seconds=2)
        assert ended == "caller hung up"
        assert call._line.current.closed_with == 1000, "the page says goodbye itself, because not every browser does"
