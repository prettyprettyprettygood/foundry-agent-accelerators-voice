"""The start page in a real browser: who to be in a demo, where to go, and that every page stays with that choice."""

from __future__ import annotations

import re

import pytest
from browsing import accessible, say, someone, too_wide
from conftest import ALLAN, KIM
from playwright.async_api import Page, expect
from running import running

from core.people import TESTER, User

BANK = "card-services"
DEBRA = User("debra", "Debra Berger", frozenset({TESTER}))
PAT = User("pat", "Pat Doe", frozenset())
CODE = "463829"  # Adele Vance, WB-61204


async def follow(page: Page, link) -> Page:
    async with page.expect_popup() as popup:
        await link.click()
    return await popup.value


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_tester_plays_both_sides_of_a_call(browser, scheme):
    async with (running(others=[BANK]) as center, someone(browser, DEBRA, color_scheme=scheme) as start):
        await start.goto(center.origin)
        await expect(start.locator("#who")).to_have_text("Signed in as Debra Berger")
        await expect(start.get_by_role("radio", name="Debra Berger")).to_be_checked()
        bank = start.locator(".center", has_text="Woodgrove Bank")
        await expect(bank.get_by_role("link")).to_have_text(["Call Brian"])
        for _ in range(5):
            await start.keyboard.press("Tab")
            if await start.evaluate("document.activeElement.type === 'radio'"):
                break
        await start.keyboard.press("ArrowDown")
        await expect(start.get_by_role("radio", name="Alex Wilber")).to_be_checked()
        await expect(bank.get_by_role("link")).to_have_text(
            ["Call Brian", "Desk", "Supervisor, no access", "Admin, no access", "Customers, no access"])
        await accessible(start)
        await start.reload()  # the choice is in the address, so it survives
        await expect(start.get_by_role("radio", name="Alex Wilber")).to_be_checked()

        caller = await follow(start, bank.get_by_role("link", name="Call Brian"))
        await expect(caller).to_have_url(f"{center.origin}/{BANK}/?as=alex")
        await caller.get_by_role("button", name="Start call").click()
        await say(caller, "WB-61204")
        await caller.locator("#code").fill(CODE)
        await caller.get_by_role("button", name="Submit").click()
        await caller.get_by_role("button", name="Talk to a person").click()

        desk = await follow(caller, caller.get_by_role("link", name="Open the desk"))
        await expect(desk.locator("header")).to_contain_text("Alex Wilber (test user), Woodgrove Bank")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(caller.locator("#state")).to_have_text("You're talking with Alex Wilber")
        await desk.fill("#message", "Hi Adele, this is Alex.")
        await desk.keyboard.press("Enter")
        await expect(caller.locator(".captions")).to_contain_text("Hi Adele, this is Alex.")
        await expect(desk.get_by_role("navigation").get_by_role("link")).to_have_text(["", "Caller", "Desk"])

        await start.get_by_text("Miriam Graham").click()
        board = await follow(start, bank.get_by_role("link", name="Supervisor"))
        await expect(board.locator("header")).to_contain_text("Miriam Graham (test user), Woodgrove Bank")
        await expect(board.locator("main")).to_contain_text("1 of 20 browser lines in use at all businesses together")
        shop = start.locator(".center", has_text="Adventure Works")
        other = await follow(start, shop.get_by_role("link", name="Supervisor"))
        await expect(other.locator("main")).to_contain_text("Nobody is on the line")
        await expect(board.locator("main")).not_to_contain_text("Nobody is on the line")

        tabs = len(start.context.pages)
        await desk.get_by_role("link", name="Start page").click()  # the one that's already open, as the same person
        await expect(start.get_by_role("radio", name="Alex Wilber")).to_be_checked()
        assert len(start.context.pages) == tabs


async def test_a_test_user_without_a_role_can_go_back_and_be_somebody_else(browser):
    async with (running(others=[BANK]) as center, someone(browser, DEBRA, expected="status of 403") as page):
        await page.goto(f"{center.origin}/{BANK}/desk?as=patti")
        main = page.get_by_role("main")
        await expect(main).to_contain_text("You're trying this as a test user.")
        await accessible(page)
        await expect(main.get_by_role("link", name="Call as a customer")).to_have_attribute(
            "href", f"{center.origin}/{BANK}/?as=patti")
        await main.get_by_role("link", name="Start page").click()
        await expect(page.get_by_role("radio", name="Patti Fernandez")).to_be_checked()


@pytest.mark.parametrize(("person", "settings", "links", "hint"), [
    (KIM, {}, ["Call Ava", "Desk"], ""),
    (ALLAN, {"caller_access": "off"}, ["Admin", "Customers"], ""),
    (PAT, {}, ["Call Ava"], "You can call. The pages for staff need a role"),
    (None, {}, ["Call Ava"], "")])
async def test_everybody_only_gets_links_that_work_for_them(browser, person, settings, links, hint):
    async with running(others=[BANK], **settings) as center, someone(browser, person) as page:
        await page.goto(center.origin)
        shop = page.locator(".center", has_text="Adventure Works")
        await expect(shop.get_by_role("link")).to_have_text(links)
        await expect(page.locator("#hint")).to_have_text(re.compile(f"^{re.escape(hint)}"))
        await expect(page.locator("#people")).to_be_hidden()
        await expect(page.locator("#links")).to_have_text("Sign out" if person else "Sign in")
        await accessible(page)


async def test_a_single_business_puts_its_name_on_the_start_page(browser):
    async with running() as center, someone(browser, DEBRA) as page:
        await page.goto(f"{center.origin}/start")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Adventure Works")
        await page.get_by_text("Irvin Sayers").click()
        customers = await follow(page, page.get_by_role("link", name="Customers"))
        await expect(customers).to_have_url(f"{center.origin}/customers?as=irvin")
        await expect(customers.locator("main")).to_contain_text("Casey Jensen")


async def test_nothing_is_cut_off_on_the_start_page(browser):
    everybody = ["insurance-claims", BANK, "it-service-desk"]
    async with running(others=everybody) as center, someone(browser, DEBRA) as page:
        for width in (320, 480, 700, 1000, 1440):
            await page.set_viewport_size({"width": width, "height": 700})
            await page.goto(f"{center.origin}/?as=patti")
            await expect(page.locator(".center")).to_have_count(4)
            assert await too_wide(page) == [], width


async def test_the_start_page_can_be_tried_again(browser):
    async with running(others=[BANK]) as center, someone(browser, DEBRA, expected="status of 500") as page:
        await page.route("**/api/start", lambda route: route.fulfill(status=500, body="{}"))
        await page.goto(center.origin)
        await page.unroute("**/api/start")
        await page.get_by_role("button", name="Try again").click()
        await expect(page.locator(".center")).to_have_count(2)
