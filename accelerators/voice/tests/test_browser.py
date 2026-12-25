"""The pages in a real browser: a caller, an associate and a supervisor at work, with sound, and axe-core everywhere.

Run `playwright install chromium` once. Without it these tests are skipped, except on CI.
"""

from __future__ import annotations

import array
import asyncio
import base64
import json
import math
import os
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from axe_playwright_python.async_playwright import Axe
from conftest import KIM, SAM
from playwright.async_api import Browser, Error, Page, async_playwright, expect
from running import eventually, running, signed_in_as
from stand_in import gate, voice_service

from core import switchboard
from core.desk import User
from core.store import MemoryStore
from core.tools import Toolbox

# The microphone is Chromium's own beeping one, and the speaker is a silent one that still keeps time.
FLAGS = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-audio-output"]
TONE = array.array("h", [int(9000 * math.sin(2 * math.pi * 440 * n / 24000)) for n in range(4800)]).tobytes()
SAMPLE = "482915"
LISTEN = """const connect = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function (to, ...rest) {
      if (to === this.context.destination && this.context.sampleRate === 24000) {
        window.speaker = new AnalyserNode(this.context, { fftSize: 256 });
        connect.call(this, window.speaker);
      }
      return connect.call(this, to, ...rest);
    };
    window.volume = () => {
      const samples = new Float32Array(256);
      window.speaker?.getFloatTimeDomainData(samples);
      return Math.max(...samples.map(Math.abs));
    };"""
SLOW_CONNECTION = """const load = AudioWorklet.prototype.addModule, send = WebSocket.prototype.send;
    AudioWorklet.prototype.addModule = async function (...script) {
      await new Promise((done) => setTimeout(done, 1000));
      return load.apply(this, script);
    };
    WebSocket.prototype.send = function (message) {
      setTimeout(() => this.readyState === WebSocket.OPEN && send.call(this, message), 300);
    };"""
SLOW_MICROPHONE = """const media = navigator.mediaDevices, open = media.getUserMedia.bind(media), all = [];
    media.getUserMedia = async (wanted) => {
      const stream = await open(wanted);
      all.push(...stream.getTracks());
      await new Promise((done) => setTimeout(done, 700));  // somebody reads the question before they answer it
      return stream;
    };
    window.live = () => all.filter((track) => track.readyState === "live").length;
    window.unplug = () => all.at(-1).dispatchEvent(new Event("ended"));"""


@pytest.fixture
async def browser():
    async with async_playwright() as playwright:
        try:
            chromium = await playwright.chromium.launch(args=FLAGS)
        except Error as error:
            if "Executable doesn't exist" in str(error) and not os.environ.get("CI"):
                pytest.skip("Run `playwright install chromium` to test the pages.")
            raise
        yield chromium
        await chromium.close()


@asynccontextmanager
async def someone(browser: Browser, user: User | None = None, *, script: str = "", expected: str = "", **options):
    """A browser window of one person. Any error on its pages fails the test, except those that match `expected`."""
    context = await browser.new_context(**options)
    await context.set_extra_http_headers(signed_in_as(user))
    problems: list[str] = []
    page = await context.new_page()
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda message: message.type == "error" and problems.append(message.text))
    await page.add_init_script(script)
    yield page
    assert [problem for problem in problems if not expected or not re.search(expected, problem)] == []
    await context.close()


async def accessible(page: Page) -> None:
    results = await Axe().run(page)
    assert not results.violations_count, results.generate_report()


async def say(page: Page, text: str) -> None:
    await page.fill("#message", text)
    await page.press("#message", "Enter")


async def verify(page: Page) -> None:
    await say(page, "AW-10427")
    await page.locator("#code").fill(SAMPLE)
    await page.get_by_role("button", name="Submit").click()


async def until(page: Page, expression: str, is_right: Callable[[Any], bool], seconds: float = 5) -> None:
    """Waits for something that only the page can measure, such as how loud its speaker is."""
    async with asyncio.timeout(seconds):
        while not is_right(await page.evaluate(expression)):
            await asyncio.sleep(0.01)


def loudest(pcm: bytes) -> int:
    return max(map(abs, array.array("h", pcm)), default=0)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_caller_cancels_an_order(browser, scheme):
    async with running(sign_in="none") as center, someone(browser, color_scheme=scheme) as page:
        await page.goto(center.base)
        await expect(page.locator("#disclosure")).to_contain_text("virtual assistant, not a person")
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
        await expect(page.locator("#steps")).to_contain_text("Done: Cancel order")
        await expect(page.locator("#chips")).to_be_visible()
        await expect(suggested).to_have_count(0)
        assert SAMPLE not in await page.inner_text("body")

        await page.get_by_role("button", name="Hang up").click()
        await expect(page.locator("#ended .receipt")).to_be_visible()
        await accessible(page)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_people_take_over_and_finish_the_job(browser, scheme):
    look = {"color_scheme": scheme, "viewport": {"width": 1280, "height": 480}}  # so low that everything scrolls
    async with (running() as center, someone(browser) as caller, someone(browser, KIM, **look) as desk,
                someone(browser, SAM, **look) as supervisor):
        await desk.goto(f"{center.base}/desk")
        await expect(desk.locator("#tickets")).to_contain_text("Nobody is waiting")
        await accessible(desk)
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Start call").click()
        await verify(caller)
        await say(caller, "I want to return the boots from order SO-46002")
        typed = "They're <b>the wrong size</b>"  # and it stays text, on every page
        await say(caller, typed)
        await expect(caller.locator(".captions")).to_contain_text(typed)
        await caller.get_by_role("button", name="Talk to a person").click()

        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(caller.locator("#state")).to_have_text("You're talking with Kim Akers")
        await desk.locator("#message").fill("Hi Casey, let me look at that.")
        await desk.keyboard.press("Enter")
        await expect(caller.locator(".captions")).to_contain_text("Hi Casey, let me look at that.")
        await expect(desk.locator("#conversation")).to_contain_text(typed)
        await accessible(desk)
        await desk.set_viewport_size({"width": 640, "height": 240})  # what's left of this window at 200%
        assert (await desk.locator("#conversation").bounding_box())["height"] > 200
        await desk.set_viewport_size(look["viewport"])

        helmet, dialog = desk.locator("#records details", has_text="SO-48215"), desk.get_by_role("dialog")
        await helmet.locator("summary").click()
        for address, answer in (("wrok", "isn't saved on the account"), ("work", None)):
            await helmet.get_by_role("button", name="Change delivery address").click()
            await dialog.get_by_label("Saved address").fill(address)
            await dialog.get_by_role("button", name="Change delivery address").click()
            if answer:  # policy leaves this to a person, who sees the reason and spots the typo
                await expect(dialog).to_contain_text(answer)
                await accessible(desk)
                await dialog.get_by_role("button", name="Cancel").click()
                typo = desk.locator("#prepared article", has_text="wrok")
                await typo.get_by_role("button", name="Discard").click()
                await expect(typo).to_contain_text("Discarded by Kim Akers")
        edition = re.compile(r"^Version \S+\. In effect since \w+ \d+, \d{4}$")
        await expect(desk.locator("#policy .mute").first).to_have_text(edition)
        await expect(caller.locator(".receipt")).to_contain_text("Change delivery address")

        await supervisor.goto(f"{center.base}/supervisor")
        await expect(supervisor.locator("#lines")).to_contain_text("1 associate at the desk")
        await supervisor.get_by_role("button", name="Read along").click()
        await expect(supervisor.locator("#said")).to_contain_text("Hi Casey, let me look at that.")
        await expect(supervisor.locator("#said")).to_contain_text(typed)
        await accessible(supervisor)
        await supervisor.keyboard.press("Escape")
        limit = supervisor.locator("#limits input").first
        await limit.fill("250")
        await limit.press("Tab")
        await expect(supervisor.locator("#log")).to_contain_text("Last changed by Sam Centrell")
        await accessible(supervisor)

        await desk.get_by_role("button", name="Finish").click()
        await accessible(desk)
        await desk.get_by_role("dialog").get_by_role("button", name="Finish").click()
        await expect(caller.locator("#ended")).to_be_visible()
        await expect(supervisor.locator("#calls")).to_contain_text("Kim Akers")


async def test_the_desk_counts_days_where_the_company_is(browser):
    """This associate's day starts almost 24 hours before the company's."""
    async with (running(scenario="insurance-claims") as center,
                someone(browser, KIM, timezone_id="Pacific/Kiritimati") as desk):
        caller = await center.call()
        await caller.hears()
        await caller.verify("CI-30418", "274936")
        await caller.says("I'd like to speak to a person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await desk.locator("#records details", has_text="VH-5512").locator("summary").click()
        await desk.get_by_role("button", name="Open a claim").click()
        await expect(desk.get_by_label("Happened on")).to_have_attribute("max", str(center.engine.pack.today()))


async def test_the_desk_does_not_pretend_to_know_how_a_transfer_went(browser):
    async with running(phone=True, transfer_target="associates") as center, someone(browser, KIM) as desk:
        tools = Toolbox(center.engine)
        about = {"call_ref": tools.call("begin_call", {})["call_ref"], "reason": "caller_request", "summary": "Help."}
        ticket = tools.call("request_handoff", about)["ticket"]
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#conversation")).to_contain_text("Ava is transferring this caller.")
        center.engine.handoffs.transfer_over(ticket)
        await expect(desk.locator("#conversation")).to_contain_text("can't tell if anyone picked up")
        tools.call("request_handoff", {**about, "transfer_failed": True})
        await expect(desk.locator("#conversation")).to_contain_text("still on the phone with Ava, and expects a call")


async def test_a_restart_ends_the_call_but_not_the_work(browser):
    store, offline = MemoryStore(), "ERR_CONNECTION"
    async with (someone(browser) as caller, someone(browser, KIM, expected=offline) as kim,
                someone(browser, SAM, expected=offline) as sam):
        async with running(store=store) as center:
            await caller.goto(center.base)
            await caller.get_by_role("button", name="Start call").click()
            await verify(caller)
            await caller.get_by_role("button", name="Talk to a person").click()
            await kim.goto(f"{center.base}/desk")
            await kim.locator(".ticket").click()
            await kim.get_by_role("button", name="Take this call").click()
            await expect(kim.locator("#message")).to_be_focused()
            await sam.goto(f"{center.base}/supervisor")
            await sam.get_by_role("button", name="Read along").click()
            await expect(sam.locator("#said")).to_contain_text("What can I do for you?")
        await expect(caller.locator("#ended")).to_contain_text("The connection was lost.")
        await expect(kim.locator("#offline")).to_be_visible()

        async with running(store=store, port=center.port):
            await expect(kim.locator("#conversation")).to_contain_text("Service stopped. Finish this ticket")
            await expect(kim.locator("#say")).to_be_hidden()
            await expect(kim.locator("#tickets")).not_to_contain_text("On the line")
            await expect(sam.locator("#said")).to_contain_text("call has ended.")
            await expect(sam.locator("#happened")).to_contain_text("Service stopped")
            for steps in (caller.locator("#steps"), sam.locator("#happened")):
                await expect(steps).to_contain_text("Caller asked for a person")  # the reason, in the desk's words
            for page in (kim, sam):
                await expect(page.locator("#toasts")).to_be_empty()
                await accessible(page)


async def test_reading_along_ends_with_the_call_even_if_that_message_gets_lost(browser):
    def loses_the_end(page_side):
        def pass_on(message):
            if json.loads(message).get("event", {}).get("type") != "ended":
                page_side.send(message)
        page_side.connect_to_server().on_message(pass_on)

    async with running() as center, someone(browser) as caller, someone(browser, SAM) as sam:
        await sam.route_web_socket("**/ws/desk*", loses_the_end)
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Start call").click()
        await sam.goto(f"{center.base}/supervisor")
        await sam.get_by_role("button", name="Read along").click()
        await expect(sam.locator("#said")).to_contain_text("What can I do for you?")
        await say(caller, "What's your return policy?")
        await expect(sam.locator("#said .unseen")).to_contain_text("within 30 days")  # for screen readers
        await caller.get_by_role("button", name="Hang up").click()
        await expect(sam.locator("#said .event")).to_have_text(["The call has ended."])


async def test_a_page_stays_open_until_the_role_is_taken_away(browser, monkeypatch):
    monkeypatch.setattr(switchboard, "RENEW", 0.5)
    async with running() as center, someone(browser, SAM, expected="403") as sam:
        connections, warnings = [], []
        sam.on("websocket", lambda socket: connections.append(socket))
        await sam.expose_function("warn", lambda: warnings.append("Reconnecting"))
        await sam.goto(f"{center.base}/supervisor")
        await sam.evaluate("""new MutationObserver(() => document.querySelector("#offline").hidden || warn())
            .observe(document.querySelector("#offline"), { attributes: true })""")
        await eventually(lambda: len(connections) >= 3)
        assert not warnings
        await expect(sam.locator("#floor")).to_contain_text("Nobody is on the line")
        await sam.context.set_extra_http_headers(signed_in_as(KIM))
        await expect(sam.get_by_role("heading", name="You don't have access to this page")).to_be_visible()


async def test_a_second_window_leaves_the_call_alone(browser, monkeypatch):
    """A page that isn't on a call connects again every 15 minutes, and here every half second."""
    monkeypatch.setattr(switchboard, "RENEW", 0.5)
    async with running() as center, someone(browser, KIM) as desk:
        caller, connections = await center.call(), []
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(desk.locator("#message")).to_be_visible()

        second = await desk.context.new_page()
        second.on("websocket", lambda socket: connections.append(socket))
        await second.goto(f"{center.base}/desk")
        join = second.get_by_role("button", name="Join the call")
        await eventually(lambda: len(connections) >= 3)
        await expect(join).to_be_visible()
        await expect(desk.locator("#message")).to_be_visible()

        await join.click()
        await expect(second.locator("#message")).to_be_visible()
        await expect(desk.get_by_role("button", name="Join the call")).to_be_visible()
        await second.reload()
        await expect(second.locator("#message")).to_be_visible()


@pytest.mark.parametrize("then", ["the caller hangs up", "the connection breaks"])
async def test_a_sign_in_that_ends_does_not_cut_off_the_caller(browser, then):
    async with running() as center, someone(browser, KIM, expected="401|Authentication failed") as desk:
        await desk.context.route("**/.auth/**", lambda route: route.fulfill(body="Sign in"))
        caller, other = await center.call(), await center.call()
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(desk.locator("#message")).to_be_visible()

        await desk.context.set_extra_http_headers({})
        await other.send("person")
        await expect(desk.locator("#expired")).to_be_visible()
        await accessible(desk)
        await desk.fill("#message", "I'm still here.")
        await desk.press("#message", "Enter")
        await caller.until("caption", speaker="associate", text="I'm still here.")
        async with desk.expect_popup() as popup:
            await desk.get_by_role("link", name="Sign in again").click()
        await expect(await popup.value).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=/desk$"))
        await desk.context.set_extra_http_headers(signed_in_as(KIM))
        await expect(desk.locator("#tickets")).to_contain_text("Waiting")
        await expect(desk.locator("#expired")).to_be_hidden()

        await desk.context.set_extra_http_headers({})
        if then == "the caller hangs up":
            await caller.send("hang_up")
        else:
            for connection in list(center.server.server_state.connections):
                connection.transport.abort()
        await expect(desk).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=%2Fdesk"))


async def test_the_desk_catches_up_after_a_hiccup(browser):
    async with running() as center, someone(browser, KIM, expected="503") as desk:
        async def busy(route):
            await route.fulfill(status=503, body="Busy")

        await desk.goto(f"{center.base}/desk")
        await expect(desk.locator("#tickets")).to_contain_text("Nobody is waiting")
        await desk.evaluate("""() => {
            window.complaints = 0;
            new MutationObserver((changes) => changes.forEach((change) => { complaints += change.addedNodes.length; }))
              .observe(document.getElementById("toasts"), { childList: true });
          }""")
        await desk.route("**/api/desk/queue", busy, times=2)
        caller = await center.call()
        await caller.send("person")
        await expect(desk.locator(".ticket")).to_be_visible()
        assert await desk.evaluate("complaints") == 1

        await desk.locator(".ticket").click()
        await expect(desk.get_by_role("button", name="Take this call")).to_be_visible()
        await desk.route("**/api/desk/tickets/*", busy, times=1)
        [ticket] = await center.ask(SAM, "GET", "/api/desk/queue")
        await center.ask(SAM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await expect(desk.locator("#caller")).to_contain_text("Sam Centrell has this one")


async def test_a_colleague_left_and_somebody_else_goes_on(browser):
    """Two callers have hung up. Their details never get mixed up, even if an answer takes its time."""
    async with running() as center, someone(browser, KIM) as kim, someone(browser, SAM) as sam:
        return_boots = "I want to return the boots from order SO-46002, they are too small"
        for account, code, *sentences in (("AW-10427", SAMPLE, return_boots, "Yes, please"),
                                          ("AW-20981", "730264", "I'd like to speak to a person")):
            caller = await center.call()
            await caller.hears()
            await caller.verify(account, code)
            for sentence in sentences:
                await caller.says(sentence)
            await caller.send("hang_up")
            await caller.closed()
        await kim.goto(f"{center.base}/desk")
        await kim.locator(".ticket", has_text="boots").click()
        await kim.get_by_role("button", name="Take this one").click()

        answered = asyncio.Event()

        async def slowly(route):
            answer = await route.fetch()
            await answered.wait()
            await route.fulfill(response=answer)

        await kim.route("**/discard", slowly)
        await kim.get_by_role("button", name="Discard").click()
        await kim.locator(".ticket").filter(has_not_text="boots").click()
        await expect(kim.locator("#caller")).to_contain_text("Morgan Lee")
        await kim.wait_for_timeout(400)  # until no other answer is on its way that would cover up a mistake
        async with kim.expect_response("**/discard"):
            answered.set()
        await kim.wait_for_timeout(100)
        assert "Morgan Lee" in await kim.locator("#caller").inner_text()

        await sam.goto(f"{center.base}/desk")
        await sam.locator(".ticket", has_text="Kim Akers").click()
        await expect(sam.locator("#caller")).to_contain_text("Kim Akers has this one")
        await sam.get_by_role("button", name="Put back").click()
        await expect(sam.get_by_role("button", name="Take this one")).to_be_visible()


async def test_the_supervisor_only_sees_numbers_that_are_true(browser):
    async with running() as center, someone(browser, SAM, expected="422|503") as sam:
        await sam.clock.install()
        await sam.goto(f"{center.base}/supervisor")
        limit = sam.locator("#limits input").first
        await expect(limit).not_to_have_value("")
        real = await limit.input_value()
        await limit.fill("99999")
        await limit.press("Enter")
        await expect(sam.locator("#toasts")).to_contain_text("must be between 0 and")
        await expect(limit).to_have_value(real)

        await sam.route("**/overview?hours=168", lambda route: route.fulfill(status=503, body="Busy"), times=1)
        await sam.locator("#hours").select_option("168")
        await expect(sam.locator("#toasts")).to_contain_text("error 503")
        async with sam.expect_response(lambda answer: answer.url.endswith("overview?hours=168") and answer.ok):
            await sam.clock.run_for(5000)


async def test_the_supervisor_sees_why_a_yes_did_not_count(browser, tmp_path):
    """The model says it in its own words, so nobody can be sure what the caller agreed to. The button is still safe."""
    async with (voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center,
                someone(browser, SAM) as sam):
        service.tools_at, mine = center.base, "I'll cancel the helmet for you, okay?"
        service.says = lambda text: mine if text.endswith("Should I go ahead?") else text
        caller = await center.call()
        await caller.hears()
        await caller.verify("AW-10427", SAMPLE)
        assert await caller.says("Cancel my helmet order") == mine
        assert await caller.says("Yes, please") == mine
        await sam.goto(f"{center.base}/supervisor")
        await sam.locator("#calls button").click()
        await expect(sam.locator("#happened")).to_contain_text("Allowed by policy: Cancel order")
        await expect(sam.locator("#happened")).to_contain_text(f"something interrupted it: “{mine}”")
        request, = [message["proposal"] for message in caller.seen if message["type"] == "proposal"]
        await caller.send("confirm", proposal_id=request["id"])
        await caller.until("proposal", proposal__status="executed")


async def test_sound_goes_both_ways_and_stops_when_the_caller_talks(browser, tmp_path):
    """Measured at the speaker and at the voice service, not by what the page says about itself."""
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN) as page):
        service.tools_at = center.base

        def microphone():
            return [base64.b64decode(e["audio"]) for e in service.received if e["type"] == "input_audio_buffer.append"]

        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await until(page, "volume()", lambda level: level > 0.1)
        await eventually(lambda: loudest(b"".join(microphone())) > 1000)

        await service.emit("input_audio_buffer.speech_started", item_id="item_1", audio_start_ms=0)
        await until(page, "volume()", lambda level: level < 0.001, seconds=0.5)
        await expect(page.locator("#state")).to_have_text("Listening")

        await page.get_by_role("button", name="Mute").click()
        await expect(page.locator("#state")).to_have_text("You're muted")
        await asyncio.sleep(0.3)
        heard = len(microphone())
        await eventually(lambda: len(microphone()) > heard + 60)
        assert loudest(b"".join(microphone()[heard:])) == 0, "the line stays open, but nobody hears anything"


@pytest.mark.parametrize("begins_by_typing", [False, True])
async def test_a_spoken_yes_counts_once_the_page_has_played_the_question(browser, tmp_path, begins_by_typing):
    """Someone who begins by typing gets the first seconds of sound before their page has a speaker for it."""
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=LISTEN + SLOW_CONNECTION) as page):
        service.tools_at = center.base
        await page.goto(center.base)
        await page.get_by_role("button", name="Type instead" if begins_by_typing else "Start call").click()
        await expect(page.locator(".captions")).to_contain_text("virtual assistant")
        if begins_by_typing:
            await page.get_by_role("button", name="Turn on microphone").click()
        await page.get_by_role("button", name="Mute").wait_for()
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE)
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator("#code")).to_be_hidden()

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


async def test_nobody_seems_to_be_talking_after_the_assistant_is_gone(browser, tmp_path):
    async with (voice_service(tmp_path) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser) as page):
        service.tools_at, here = center.base, {"response_id": "r9", "item_id": "a9"}
        await page.goto(center.base)
        await page.get_by_role("button", name="Type instead").click()
        await expect(page.locator(".captions")).to_contain_text("virtual assistant")
        await service.emit("response.created", response={"id": "r9"})
        await service.emit("response.output_audio_transcript.delta", **here, delta="Your order ships on")
        await expect(page.locator("#state")).to_have_text("Ava is speaking")
        await service.link.close()
        await expect(page.locator("#state")).to_have_text("An associate is on the way")
        await expect(page.locator(".captions")).to_contain_text("Your order ships on (interrupted)")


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
        await page.get_by_role("button", name="Call again").click()
        await say(page, "AW-10427")
        await page.get_by_role("button", name="I don't have it").dblclick()
        await expect(page.locator("#code")).to_be_hidden()
        assert sent.count("keypad_cancel") == 1
        await say(page, "AW-10427")
        await page.locator("#code").fill(SAMPLE[:4])
        await page.get_by_role("button", name="Hang up").click()
        await expect(page.locator("#code")).to_have_value("")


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
    fits = """() => {
        const wide = document.documentElement.scrollWidth > innerWidth;
        const covered = [...document.querySelectorAll('#start, #hang-up, #person, #send, .card button')]
          .filter((button) => button.checkVisibility()).filter((button) => {
            button.scrollIntoView({ block: 'nearest' });
            const { left, top, width, height } = button.getBoundingClientRect();
            return !button.contains(document.elementFromPoint(left + width / 2, top + height / 2));
          }).map((button) => button.id || button.textContent);
        return wide ? ['the page scrolls sideways', ...covered] : covered;
      }"""
    async with running(sign_in="none") as center, someone(browser, viewport={"width": width, "height": height}) as page:
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").wait_for()
        assert await page.evaluate(fits) == []
        await page.get_by_role("button", name="Start call").click()
        await say(page, "Please cancel order SO-48215")
        await say(page, "AW-10427")
        await expect(page.locator("#code")).to_be_visible()
        assert await page.evaluate(fits) == []
        await page.locator("#code").fill(SAMPLE)
        await page.get_by_role("button", name="Submit").click()
        await page.locator(".card.ask").wait_for()
        assert await page.evaluate(fits) == []


async def test_someone_without_a_role_is_told_what_to_do(browser):
    alex = User("alex", "Alex", frozenset())
    async with running() as center, someone(browser, alex, expected="status of 403") as page:
        await page.goto(f"{center.base}/desk")
        await expect(page.get_by_role("main")).to_contain_text("needs the Associate or Supervisor role")
        await accessible(page)
