"""Make the pictures in docs/media again, from the real pages with the simulator behind them. Needs no Azure.

    python scripts/record_media.py              # everything, light and dark
    python scripts/record_media.py call desk    # only some of them. PICTURES at the end has all names

Run it after a change to the pages. Besides the development requirements it needs Pillow (`pip install pillow`) and
Chromium (`playwright install chromium`). The two GIFs show one picture per step, so they say nothing about speed.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import io
import math
import re
import sys
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image
from playwright.async_api import Browser, Locator, Page, async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in ("src/api", "tests", "evals")]

from browsing import use_phone  # noqa: E402
from by_number import ACCOUNT, ADELE, DIEGO, KEY, MEGAN, OURS, SECRET  # noqa: E402
from exchange import Exchange  # noqa: E402
from running import Running, running, signed_in_as  # noqa: E402

from core.dialer import ANSWERED, Dialer  # noqa: E402
from core.links.simulator import Simulator  # noqa: E402
from core.people import ADMIN, ASSOCIATE, SUPERVISOR, TESTER, User  # noqa: E402
from core.phones import BUSY  # noqa: E402
from core.report import Report  # noqa: E402
from core.samples import Samples  # noqa: E402

MEDIA = ROOT / "docs" / "media"
KIM = User("a1", "Kim Akers", frozenset({ASSOCIATE}))
SAM = User("s1", "Sam Centrell", frozenset({ASSOCIATE, SUPERVISOR}))
ALLAN = User("d1", "Allan Deyoung", frozenset({ADMIN}))
DEBRA = User("t1", "Debra Berger", frozenset({TESTER}))
OTHERS = ["insurance-claims", "card-services", "it-service-desk"]
MICROPHONE = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-audio-output"]
COLORS = {"light": ("#e3e9f2", "#1b2333", "#2459c4"), "dark": ("#0f1420", "#e6ebf5", "#2f63d6")}
FILM, WIDE, TALL, SMALL, CAPTION = (1240, 700), (1440, 860), (1440, 1060), (560, 800), 64


@asynccontextmanager
async def window(browser: Browser, theme: str, size: tuple[int, int], user: User | None = None) -> AsyncIterator[Page]:
    context = await browser.new_context(
        viewport={"width": size[0], "height": size[1]}, color_scheme=theme, device_scale_factor=1.5
    )
    await context.set_extra_http_headers(signed_in_as(user))
    yield await context.new_page()
    await context.close()


class Film:
    """Steps of a story. Each one is a page, under one sentence that says what happens."""

    def __init__(self, stage: Page, theme: str):
        self.stage, self.theme = stage, theme
        self.frames: list[Image.Image] = []
        self.seconds: list[float] = []

    async def shot(self, page: Page, sentence: str, seconds: float = 3.0) -> None:
        await settled(page)
        picture = base64.b64encode(await page.screenshot()).decode()
        ground, ink, accent = COLORS[self.theme]
        style = (
            f"body {{ margin: 0; background: {ground}; color: {ink};"
            " font: 600 21px 'Segoe UI', system-ui, sans-serif }"
            f"p {{ margin: 0; height: {CAPTION}px; line-height: {CAPTION}px; padding: 0 20px }}"
            "b { display: inline-block; width: 30px; height: 30px; margin-right: 12px; border-radius: 50%;"
            f" background: {accent}; color: #fff; font-size: 16px; line-height: 30px; text-align: center }}"
            "img { display: block }"
        )
        await self.stage.set_content(
            f"<style>{style}</style><p><b>{len(self.frames) + 1}</b>{html.escape(sentence)}</p>"
            f'<img src="data:image/png;base64,{picture}" width="{FILM[0]}" height="{FILM[1]}">'
        )
        self.frames.append(Image.open(io.BytesIO(await self.stage.screenshot())))
        self.seconds.append(seconds)

    def save(self, name: str) -> None:
        target = MEDIA / f"{name}-{self.theme}.gif"
        first, *rest = with_256_colors(self.frames)
        first.save(
            target,
            save_all=True,
            append_images=rest,
            duration=[int(seconds * 1000) for seconds in self.seconds],
            loop=0,
            optimize=False,
        )
        print(f"{target.relative_to(ROOT)}: {len(self.frames)} steps, {target.stat().st_size // 1024} KB")


class Closest(dict):
    """Which of `colors` is closest to a color. Pillow's own way is rougher: it turns white into almost white."""

    def __init__(self, colors: list[tuple[int, ...]]):
        super().__init__()
        self.colors = colors

    def __missing__(self, pixel: int) -> int:
        color = pixel.to_bytes(4, sys.byteorder)[:3]
        self[pixel] = best = min(range(len(self.colors)), key=lambda index: math.dist(color, self.colors[index]))
        return best


def with_256_colors(pictures: list[Image.Image]) -> list[Image.Image]:
    """The most common colors stay exactly as they are, except those that nobody could tell from a more common one. All
    pictures share one palette, so that colors don't jump in a film."""
    pixels = [memoryview(picture.convert("RGBX").tobytes()).cast("I") for picture in pictures]
    count = Counter()
    for picture in pixels:
        count.update(picture)
    colors: list[tuple[int, ...]] = []
    for pixel, _ in count.most_common():
        color = tuple(pixel.to_bytes(4, sys.byteorder)[:3])
        if len(colors) < 40 or all(math.dist(color, other) > 12 for other in colors):
            colors.append(color)
        if len(colors) == 256:
            break
    closest = Closest(colors)
    results = []
    for picture, original in zip(pixels, pictures, strict=True):
        result = Image.frombytes("P", original.size, bytes(map(closest.__getitem__, picture)))
        result.putpalette([channel for color in colors for channel in color])
        results.append(result)
    return results


async def settled(page: Page) -> None:
    """Until Ava is done, on a caller's page, and the page has finished its transitions."""
    await expect(page.locator("#state", has_text=re.compile("One moment|is speaking"))).to_have_count(0)
    await asyncio.sleep(0.6)


async def still(page: Page, name: str, theme: str, part: Locator | None = None) -> None:
    await settled(page)
    [picture] = with_256_colors([Image.open(io.BytesIO(await (part or page).screenshot()))])
    target = MEDIA / f"{name}-{theme}.png"
    picture.save(target, optimize=True)
    print(f"{target.relative_to(ROOT)}: {picture.size[0]} x {picture.size[1]}, {target.stat().st_size // 1024} KB")


async def say(page: Page, text: str) -> None:
    await page.fill("#message", text)
    await page.press("#message", "Enter")


async def heard(page: Page, text: str) -> None:
    await expect(page.locator(".captions")).to_contain_text(text)


async def call_in(page: Page, center: Running, request: str, account: str, code: str) -> None:
    await page.goto(center.base)
    await page.locator("#callers label", has_text=account).click()
    await page.get_by_role("button", name="Start call").click()
    await heard(page, "What can I do for you?")
    await say(page, request)
    await heard(page, "five digits?")
    await say(page, account)
    await heard(page, "code on your screen.")
    await page.locator("#code").fill(code)


async def look_behind(page: Page) -> None:
    await page.get_by_role("button", name="Behind the call").click()


async def call(browser: Browser, center: Running, theme: str) -> None:
    """Ava cancels an order alone, and says no to a return that policy doesn't allow."""
    async with window(browser, theme, FILM) as page, window(browser, theme, (FILM[0], FILM[1] + CAPTION)) as stage:
        film = Film(stage, theme)
        await page.goto(center.base)
        await film.shot(page, "Callers see that Ava is an AI assistant before the call starts.", 3.5)
        await page.get_by_role("button", name="Start call").click()
        await heard(page, "What can I do for you?")
        await say(page, "Please cancel my helmet order")
        await heard(page, "five digits?")
        await look_behind(page)
        await film.shot(page, "Ava needs to know who is calling. On the right, this demo shows what's behind the call.")
        await say(page, "It's AW-10427")
        await heard(page, "code on your screen.")
        await page.locator("#code").fill("4829")
        await film.shot(page, "The code goes from the keypad to the API. The AI model never gets it.", 3.5)
        await page.locator("#code").fill("482915")
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator(".card.ask")).to_contain_text("Should I go ahead?")
        await film.shot(page, "Policy, in code, allows the change. Ava reads back exactly what will happen.", 4)
        await say(page, "Yes, go ahead")
        await expect(page.locator(".receipt")).to_contain_text("reference")
        await film.shot(page, "Only after that yes, the API cancels the order.", 3.5)
        await say(page, "Can I still return my hiking boots?")
        await heard(page, "reason for the return?")
        await say(page, "They're too small")
        await heard(page, "get an associate?")
        await film.shot(page, "The boots are past the return window. Policy says no, so Ava offers a person.", 4)
        film.save("call")


async def handoff(browser: Browser, center: Running, theme: str) -> None:
    """A return above the limit goes to an associate, who joins the same call."""
    async with (
        window(browser, theme, FILM) as caller,
        window(browser, theme, FILM, KIM) as desk,
        window(browser, theme, (FILM[0], FILM[1] + CAPTION)) as stage,
    ):
        film = Film(stage, theme)
        await desk.goto(center.base + "/desk")
        await call_in(caller, center, "I want to send back the touring wheelset", "AW-20981", "730264")
        await look_behind(caller)
        await caller.get_by_role("button", name="Submit").click()
        await heard(caller, "reason for the return?")
        await say(caller, "It's the wrong size")
        await heard(caller, "Would you like me to connect you?")
        await film.shot(caller, "Morgan's return is above Ava's limit. Ava prepares it and offers a person.", 4)
        await say(caller, "Yes please")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#prepared")).to_contain_text("wheelset")
        await film.shot(desk, "Kim, an associate, sees who is calling, why, and what is ready to approve.", 4)
        await desk.get_by_role("button", name="Take this call").click()
        await expect(caller.locator("#state")).to_have_text("You're talking with Kim Akers")
        await say(desk, "Hi Morgan, this is Kim. I have your return right here, so no need to repeat anything.")
        await heard(caller, "repeat anything")
        await say(caller, "Oh, great. Thank you!")
        await heard(desk, "Thank you!")
        await film.shot(desk, "Kim joins the same call, and Ava is out of it.", 3.5)
        await desk.get_by_role("button", name="Approve").first.click()
        dialog = desk.get_by_role("dialog")
        await expect(dialog).to_be_visible()
        await film.shot(desk, "Kim reads the prepared return to Morgan, and decides.", 3.5)
        await dialog.get_by_role("button", name="Approve").click()
        await expect(caller.locator(".receipt")).to_contain_text("reference")
        await film.shot(caller, "Morgan gets the reference at once. The audit trail names Kim.", 4)
        film.save("handoff")


async def caller_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, (1280, 760)) as page:
        await call_in(page, center, "Please cancel my helmet order", "AW-10427", "482915")
        await page.get_by_role("button", name="Submit").click()
        await expect(page.locator(".card.ask")).to_contain_text("Should I go ahead?")
        await still(page, "caller", theme)


async def morgan_waits(caller: Page, desk: Page, center: Running) -> None:
    """Two days after a first call, Morgan calls again and needs a person. The ticket is open at Kim's desk."""
    now = center.engine.calls.clock
    two_days_ago = Afternoon(center, minutes=2 * 24 * 60)
    await play(caller, center, two_days_ago, "Where's my mountain bike?", "AW-20981", "730264", ["No, that's all"])
    await expect(caller.locator("#ended")).to_be_visible()
    center.engine.calls.clock = now
    await call_in(caller, center, "I want to send back the touring wheelset", "AW-20981", "730264")
    await caller.get_by_role("button", name="Submit").click()
    await heard(caller, "reason for the return?")
    await say(caller, "It's the wrong size")
    await heard(caller, "Would you like me to connect you?")
    await say(caller, "Yes please")
    await desk.goto(center.base + "/desk")
    await desk.locator(".ticket").click()


async def desk_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, SMALL) as caller, window(browser, theme, TALL, KIM) as desk:
        await morgan_waits(caller, desk, center)
        await desk.get_by_role("button", name="Take this call").click()
        await say(desk, "Hi Morgan, this is Kim. I have your return right here.")
        await heard(caller, "right here")
        await still(desk, "desk", theme)


async def phone_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, SMALL) as caller, window(browser, theme, TALL, KIM) as desk:
        await morgan_waits(caller, desk, center)
        await use_phone(desk)
        await desk.get_by_role("button", name="Take this call").click()
        await expect(desk.locator("#caller")).to_contain_text("Ringing your phone")
        await still(desk, "phone", theme)


class Afternoon:
    """The API's clock, up to three o'clock, whenever this runs. It moves on between typed lines, because typing takes a
    script two seconds, and a real call a minute or two."""

    def __init__(self, center: Running, minutes: int):
        now = datetime.now(ZoneInfo(center.engine.pack.meta["timeZone"]))
        since_three = (now - now.replace(hour=15, minute=0)) % timedelta(days=1)
        self.behind = timedelta(minutes=minutes)
        center.engine.calls.clock = lambda: datetime.now(UTC) - since_three - self.behind

    def passes(self, **time: float) -> None:
        self.behind = max(self.behind - timedelta(**time), timedelta())


async def an_afternoon(browser: Browser, center: Running, theme: str, desk: Page) -> None:
    """Four calls that Ava finishes alone, and one that Kim takes over."""
    time = Afternoon(center, minutes=50)
    alone = [
        ("Please cancel my helmet order", "AW-10427", "482915", ["Yes, go ahead", "No, that's all"]),
        ("Send my tent to the cabin", "AW-31556", "615839", ["Yes, please", "No, thank you"]),
        ("What's your return policy?", "", "", ["No, that's all"]),
        ("I'd like to return the rain jacket", "AW-10427", "482915", ["It's the wrong size", "Yes", "No, that's all"]),
    ]
    await desk.goto(center.base + "/desk")
    for index, (request, account, code, lines) in enumerate(alone):
        async with window(browser, theme, SMALL) as caller:
            await play(caller, center, time, request, account, code, lines)
        time.passes(minutes=4 + 3 * index)
    async with window(browser, theme, SMALL) as caller:
        await play(caller, center, time, "I want to send back the touring wheelset", "AW-20981", "730264",
                   ["It's the wrong size", "Yes please"])
        await expect(desk.locator(".ticket")).to_be_visible()
        time.passes(seconds=18)
        await desk.get_by_role("button", name="Take the next call").click()
        await expect(caller.locator("#state")).to_have_text("You're talking with Kim Akers")
        time.passes(seconds=70)
        await desk.get_by_role("button", name="Approve").first.click()
        await desk.get_by_role("dialog").get_by_role("button", name="Approve").click()
        await expect(caller.locator(".receipt")).to_contain_text("reference")
        await desk.get_by_role("button", name="Finish").click()
        await desk.get_by_role("dialog").get_by_role("button", name="Finish").click()
        await expect(caller.locator("#ended")).to_be_visible()
    time.behind = timedelta()


async def supervisor_page(browser: Browser, center: Running, theme: str) -> None:
    async with (window(browser, theme, WIDE, SAM) as page, window(browser, theme, WIDE, KIM) as desk,
                window(browser, theme, SMALL) as caller):
        await an_afternoon(browser, center, theme, desk)
        await call_in(caller, center, "Cancel the mountain bike", "AW-20981", "730264")
        await caller.get_by_role("button", name="Submit").click()
        await heard(caller, "Would you like me to connect you?")
        await page.goto(center.base + "/supervisor")
        await expect(page.locator("#now")).to_contain_text("AW-20981")
        await still(page, "supervisor", theme)


async def assistant_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, (1440, 950), SAM) as page, window(browser, theme, WIDE, KIM) as desk:
        await an_afternoon(browser, center, theme, desk)
        await page.goto(center.base + "/assistant")
        await expect(page.get_by_text("last 7 days, with 5 calls")).to_be_visible()
        await still(page, "assistant", theme)


async def admin_page(browser: Browser, center: Running, theme: str) -> None:
    """At five on the last Friday, so that the newest day has calls whenever this runs."""
    pack = center.engine.pack
    now = datetime.now(ZoneInfo(pack.meta["timeZone"]))
    friday = (now - timedelta(days=(now.weekday() - 4) % 7)).replace(hour=17, minute=0)
    five = (friday if friday <= now else friday - timedelta(days=7)).astimezone(UTC)
    center.engine.calls.clock = lambda: five
    report = Report(center.engine, None, Samples(pack, center.engine.calls.clock))
    center.app.state.centers[""] = replace(center.center, report=report)
    async with window(browser, theme, (1440, 900), SAM) as page:
        await page.goto(center.base + "/admin")
        await expect(page.locator("#rows tr").first).to_be_visible()
        await still(page, "admin", theme)


async def forwarding_list(browser: Browser, center: Running, theme: str) -> None:
    """Whose phones ring for callers, and how that went this afternoon."""
    numbers, time = center.center.forwarding.numbers, Afternoon(center, minutes=50)
    for name, number, queues in (("Adele Vance", ADELE, ["returns", "orders"]), ("Diego Siciliani", DIEGO, []),
                                 ("Megan Bowen", MEGAN, ["care"])):
        numbers.add(ALLAN, name, number, queues)
    adele, diego, megan = numbers.all()
    numbers.switch(ALLAN, megan["id"], False)
    numbers.tried(diego, BUSY)
    time.passes(minutes=20)
    numbers.tried(adele, ANSWERED)
    async with window(browser, theme, (800, 900), ALLAN) as page:
        await page.goto(center.base + "/admin")
        part = page.locator("#forwarding")
        await expect(part.get_by_role("listitem")).to_have_count(3)
        await still(page, "forwarding", theme, part)


async def start_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, (1280, 940), DEBRA) as page:
        await page.goto(center.origin + "/staff?as=miriam")
        await expect(page.get_by_role("radio", name="Miriam Graham")).to_be_checked()
        await expect(page.locator(".center")).to_have_count(1 + len(OTHERS))
        await still(page, "start", theme)


async def customers_page(browser: Browser, center: Running, theme: str) -> None:
    async with window(browser, theme, WIDE, ALLAN) as page:
        await page.goto(center.base + "/customers")
        await page.locator("#people .ticket", has_text="Casey Jensen").click()
        await expect(page.locator("#one h2")).to_have_text("Casey Jensen")
        await still(page, "customers", theme)


async def play(page: Page, center: Running, time: Afternoon, request: str, account: str, code: str,
               lines: list[str]) -> None:
    await page.goto(center.base)
    await page.get_by_role("button", name="Start call").click()
    await heard(page, "What can I do for you?")
    said = [request, account] if account else [request]
    for line in said + lines:
        time.passes(seconds=14)
        await say(page, line)
        if line == account:
            await heard(page, "code on your screen.")
            await page.locator("#code").fill(code)
            await page.get_by_role("button", name="Submit").click()
        await asyncio.sleep(1)


PICTURES = {
    "call": call, "handoff": handoff, "caller": caller_page, "desk": desk_page, "phone": phone_page,
    "supervisor": supervisor_page, "admin": admin_page, "forwarding": forwarding_list, "customers": customers_page,
    "assistant": assistant_page, "start": start_page,
}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pictures", nargs="*", help=f"any of {', '.join(PICTURES)} (default: all)")
    parser.add_argument("--theme", choices=list(COLORS), help="only this theme (default: both)")
    options = parser.parse_args()
    if unknown := set(options.pictures) - set(PICTURES):
        parser.error(f"There's no picture named {', '.join(sorted(unknown))}. Choose from: {', '.join(PICTURES)}.")
    MEDIA.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=MICROPHONE)
        for name in options.pictures or PICTURES:
            for theme in [options.theme] if options.theme else COLORS:
                others, phones = OTHERS if name == "start" else (), Exchange() if name == "phone" else None
                dialer = Dialer(ACCOUNT, KEY, SECRET, OURS, "", asyncio.to_thread) if name == "forwarding" else None
                async with running(backend=partial(Simulator, pace=0.01), others=others, phones=phones,
                                   dialer=dialer) as center:
                    await PICTURES[name](browser, center, theme)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
