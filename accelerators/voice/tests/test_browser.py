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
from contextlib import asynccontextmanager

import pytest
from axe_playwright_python.async_playwright import Axe
from conftest import KIM, SAM
from playwright.async_api import Browser, Error, Page, async_playwright, expect
from running import eventually, running, signed_in_as
from stand_in import gate, voice_service

from core import switchboard
from core.desk import User
from core.store import MemoryStore

# The microphone is Chromium's own beeping one, and the speaker is a silent one that still keeps time.
FLAGS = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-audio-output"]
TONE = array.array("h", [int(9000 * math.sin(2 * math.pi * 440 * n / 24000)) for n in range(4800)]).tobytes()
SAMPLE = "482915"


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
    """A browser window of one person. Any error on its pages fails the test, except the `expected` one."""
    context = await browser.new_context(**options)
    await context.set_extra_http_headers(signed_in_as(user))
    problems: list[str] = []
    page = await context.new_page()
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda message: message.type == "error" and problems.append(message.text))
    await page.add_init_script(script)
    yield page
    assert [problem for problem in problems if not expected or expected not in problem] == []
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


async def test_sound_goes_both_ways_and_stops_when_the_caller_talks(browser, tmp_path):
    """Measured at the speaker and at the voice service, not by what the page says about itself."""
    listen = """const connect = AudioNode.prototype.connect;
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
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=listen) as page):
        service.tools_at = center.base

        def microphone():
            return [base64.b64decode(e["audio"]) for e in service.received if e["type"] == "input_audio_buffer.append"]

        async def volume(is_right, seconds):
            async with asyncio.timeout(seconds):
                while not is_right(await page.evaluate("volume()")):
                    await asyncio.sleep(0.01)

        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await volume(lambda level: level > 0.1, seconds=5)
        await eventually(lambda: loudest(b"".join(microphone())) > 1000)

        await service.emit("input_audio_buffer.speech_started", item_id="item_1", audio_start_ms=0)
        await volume(lambda level: level < 0.001, seconds=0.5)
        await expect(page.locator("#state")).to_have_text("Listening")

        await page.get_by_role("button", name="Mute").click()
        await expect(page.locator("#state")).to_have_text("You're muted")
        await asyncio.sleep(0.3)
        heard = len(microphone())
        await eventually(lambda: len(microphone()) > heard + 60)
        assert loudest(b"".join(microphone()[heard:])) == 0, "the line stays open, but nobody hears anything"


async def test_a_dead_audio_device_does_not_stop_the_call(browser, tmp_path):
    stuck = "Object.defineProperty(AudioContext.prototype, 'currentTime', { get: () => 0.01 })"
    async with (voice_service(tmp_path, TONE) as (service, backend),
                running(sign_in="none", backend=backend, gate=gate(), speaks=True) as center,
                someone(browser, script=stuck) as page):
        service.tools_at = center.base
        await page.goto(center.base)
        await page.get_by_role("button", name="Start call").click()
        await expect(page.locator("#toasts")).to_contain_text("please read along")
        await expect(page.locator("#state")).to_have_text("Your turn")
        await say(page, "What's your return policy?")
        await expect(page.locator(".captions")).to_contain_text("within 30 days")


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
