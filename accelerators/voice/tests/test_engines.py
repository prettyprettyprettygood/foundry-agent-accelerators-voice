"""The pages in the engines of Chrome, Firefox and Safari. All other tests of the pages use Chrome's."""

from __future__ import annotations

import pytest
from browsing import SAMPLE, out_of_line, say, someone, take_call, too_wide
from playwright.async_api import expect
from running import running

SHOWS = {"/": "Call Emma", "/staff": "Contoso Insurance", "": "Start call", "desk": "1 waiting",
         "supervisor": "On the line now", "admin": "The last versions of the agent", "customers": "Casey Jensen",
         "assistant": "A person takes over"}
OTHERS = ["insurance-claims", "card-services", "it-service-desk"]


@pytest.mark.parametrize("name", SHOWS)
@pytest.mark.parametrize("browser", ["chromium", "firefox", "webkit"], indirect=True)
async def test_nothing_is_cut_off_or_out_of_line_at_any_width(browser, name):
    others = () if name in ("desk", "supervisor", "admin", "customers", "assistant") else OTHERS
    async with running(sign_in="none", others=others) as center, someone(browser) as page:
        caller = await center.call()
        await caller.verify()
        await caller.send("person")
        await page.goto(center.origin + name if name.startswith("/") else f"{center.base}/{name}")
        await expect(page.locator("body")).to_contain_text(SHOWS[name])
        if name == "":
            assert await out_of_line(page) == []
            await page.get_by_role("button", name="Behind the call").click()
        if name == "desk":
            await page.locator(".ticket").click()
            await expect(page.locator("#details")).to_contain_text("What happened")
            # The most that the top bar has to hold
            await page.evaluate("document.querySelector('#expired').hidden = false")
        for width in range(375, 1500, 15):
            await page.set_viewport_size({"width": width, "height": 900})
            assert (await too_wide(page), await out_of_line(page)) == ([], []), width


@pytest.mark.parametrize("browser", ["firefox", "webkit"], indirect=True)
async def test_a_call_with_the_mouse(browser):
    """Safari doesn't give the focus to a button that's clicked, and typing has to go on all the same."""
    async with running(sign_in="none") as center, someone(browser) as caller, someone(browser) as desk:
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Start call").click()
        await say(caller, "AW-10427")
        await caller.locator("#code").fill("111111")
        await caller.get_by_role("button", name="Submit").click()
        await expect(caller.locator("#keypad-problem")).to_contain_text("didn't match")
        await expect(caller.locator("#code")).to_be_focused()
        await caller.keyboard.type(SAMPLE)
        await caller.get_by_role("button", name="Submit").click()
        await expect(caller.locator(".captions")).to_contain_text("Casey")
        await caller.get_by_role("button", name="Talk to a person").click()

        await take_call(desk, center.base)
        await say(desk, "Hi, how can I help?")
        await expect(caller.locator(".captions")).to_contain_text("Hi, how can I help?")
        await say(caller, "Where is my order?")
        await expect(desk.locator(".captions")).to_contain_text("Where is my order?")
        await caller.get_by_role("button", name="Hang up").click()
        await expect(caller.locator("#ended")).to_contain_text("Call again")
