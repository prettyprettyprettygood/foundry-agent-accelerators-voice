"""What the tests of the pages share: people with a browser window, and what they do in it."""

from __future__ import annotations

import array
import asyncio
import math
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from axe_playwright_python.async_playwright import Axe
from playwright.async_api import Browser, Locator, Page, Route, expect
from running import signed_in_as

from core.people import User

# The microphone is Chromium's own beeping one, and the speaker is a silent one that still keeps time.
FLAGS = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-audio-output"]
TONE = array.array("h", [int(9000 * math.sin(2 * math.pi * 440 * n / 24000)) for n in range(4800)]).tobytes()
SAMPLE = "482915"
LISTEN = """const connect = AudioNode.prototype.connect, outputs = [];
    AudioNode.prototype.connect = function (to, ...rest) {
      if (to === this.context.destination) {
        outputs.push(new AnalyserNode(this.context, { fftSize: 256 }));
        connect.call(this, outputs.at(-1));
      }
      return connect.call(this, to, ...rest);
    };
    window.volume = () => Math.max(0, ...outputs.map((output) => {
      const samples = new Float32Array(256);
      output.getFloatTimeDomainData(samples);
      return Math.max(...samples.map(Math.abs));
    }));"""
DEVICE = """const Context = AudioContext;
    window.AudioContext = class extends Context {
      constructor(options) { super({ sampleRate: RATE, ...options }); }
    };"""  # what a page gets unless it asks for another rate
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

VOICE = """window.said = [];
    let stopped = -Infinity;
    window.SpeechSynthesisUtterance = function (text) { this.text = text; };
    speechSynthesis.getVoices = () => [{ lang: "en-US", localService: true, default: true }];
    speechSynthesis.cancel = () => { stopped = performance.now(); };
    speechSynthesis.speak = ({ text }) => performance.now() - stopped > 50 && said.push(text);"""  # real ones need that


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


async def on_top(element: Locator) -> bool:
    """Whether people can see where it begins, or if the top bar or something else is in front of it."""
    return await element.evaluate("""(it) => {
        const { left, top } = it.getBoundingClientRect();
        return it.contains(document.elementFromPoint(left + 2, top + 2));
      }""")


async def too_wide(page: Page) -> list[str]:
    """What sticks out of its panel, so that somebody can't see all of it: a box, or the text in it."""
    return await page.evaluate("""() => {
        const cuts = (it) => getComputedStyle(it).overflowX !== "visible", text = new Range();
        const panel = (it) => (!it || cuts(it) ? it ?? document.documentElement : panel(it.parentElement));
        const box = (it) => (it.nodeType === Node.TEXT_NODE ? (text.selectNode(it), text) : it);
        const right = (it) => box(it).getBoundingClientRect().right;
        return [...document.querySelectorAll("body :not(.unseen, .unseen *)")].filter((it) => {
          if (!it.checkVisibility()) return false;
          const words = cuts(it) ? [] : [...it.childNodes].filter((part) => part.nodeType === Node.TEXT_NODE);
          return Math.max(...[it, ...words].map(right)) > Math.min(right(panel(it.parentElement)), innerWidth) + 1;
        }).map((it) => it.id || it.className || it.tagName);
      }""")


async def out_of_line(page: Page) -> list[str]:
    """Where the top bar's edges aren't those of the page below it, and cards side by side whose links aren't level."""
    return await page.evaluate("""() => {
        const box = (it) => it.getBoundingClientRect(), far = (a, b) => Math.abs(a - b) > 1, wrong = [], rows = {};
        const all = (what) => [...document.querySelectorAll(what)].filter((it) => it.checkVisibility());
        const parts = all("main > *").map(box), bar = box(document.querySelector("header .group"));
        if (far(box(document.querySelector("h1")).left, Math.min(...parts.map((it) => it.left)))) wrong.push("left");
        // On narrow screens, the top bar has more than one line
        if (innerWidth > 760 && far(bar.right, Math.max(...parts.map((it) => it.right)))) wrong.push("right");
        for (const card of all(".center")) {
          (rows[box(card).top] ??= []).push([...card.querySelectorAll("a")].map((it) => box(it).top));
        }
        const level = ([first, ...rest]) => rest.every((tops) => tops.every((top, n) => !far(top, first[n])));
        return Object.values(rows).every(level) ? wrong : [...wrong, "links"];
      }""")


async def broken_words(page: Page) -> list[str]:
    """Words with a line break in the middle, because something next to them left too little room."""
    return await page.evaluate("""() => {
        const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), word = new Range(), broken = [];
        const unseen = (it) => it && (getComputedStyle(it).clipPath !== "none" || unseen(it.parentElement));
        while (texts.nextNode()) {
          const { currentNode: text } = texts;
          if (!text.parentElement.checkVisibility() || unseen(text.parentElement)) continue;
          for (const { 0: letters, index } of text.data.matchAll(/(?<![\\p{L}\\d])\\p{L}+(?![\\p{L}\\d])/gu)) {
            word.setStart(text, index);
            word.setEnd(text, index + letters.length);
            const [first, ...others] = [...word.getClientRects()].filter((part) => part.width);
            if (others.some((part) => part.top >= first.bottom)) broken.push(letters);
          }
        }
        return broken;
      }""")


async def follow(page: Page, link: Locator) -> Page:
    """Our links open in a tab of their own."""
    async with page.expect_popup() as popup:
        await link.click()
    return await popup.value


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


async def take_call(desk: Page, base: str, query: str = "") -> None:
    """The first in the queue."""
    await desk.goto(f"{base}/desk{query}")
    await desk.locator(".ticket").first.click()
    await desk.get_by_role("button", name="Take this call").click()
    await expect(desk.locator("#message")).to_be_visible()


async def use_phone(desk: Page, address: str = "kim@sip.example.com") -> None:
    await desk.locator("#phone").click()
    dialog = desk.get_by_role("dialog")
    await dialog.get_by_label("SIP address of your phone").fill(address)
    await dialog.get_by_role("button", name="Use my phone").click()


@asynccontextmanager
async def held(page: Page, url: str, **answer: Any):
    """The next answer to `url` takes until the end of this block to arrive. What it says was decided at the start, or
    is `answer`. The event tells when that was."""
    decided, over = asyncio.Event(), asyncio.Event()

    async def hold(route: Route) -> None:
        real = None if answer else await route.fetch()
        decided.set()
        await over.wait()
        await route.fulfill(response=real, **answer)

    await page.route(url, hold, times=1)
    yield decided
    async with page.expect_response(url):
        over.set()
    await page.wait_for_timeout(100)  # until the page has made something of it
