"""Where people come in, in a real browser: callers at /, and staff at /staff, where testers can work as others."""

from __future__ import annotations

import re

import pytest
from browsing import accessible, broken_words, follow, say, someone, too_wide
from conftest import ALLAN, KIM, SAM
from playwright.async_api import expect
from running import running

from core.people import TESTER, User

BANK = "card-services"
EVERYBODY = ["insurance-claims", BANK, "it-service-desk"]
DEBRA = User("debra", "Debra Berger", frozenset({TESTER}))
PAT = User("pat", "Pat Doe", frozenset())
CODE = "463829"  # Adele Vance, WB-61204


# ---- callers ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("demo", [True, False])
@pytest.mark.parametrize("person", [None, SAM])
async def test_nothing_leads_a_caller_to_the_staffs_side(browser, person, demo):
    """Not even a supervisor who calls sees that there is one."""
    async with running(others=[BANK], demo=demo) as center, someone(browser, person) as page:
        loaded, links = set(), set()
        page.on("request", lambda request: loaded.add(request.url.removeprefix(center.origin)))

        async def look() -> None:
            links.update(await page.evaluate("[...document.querySelectorAll('a')].map((it) => it.href)"))

        await page.goto(center.origin)
        await expect(page.get_by_role("main").get_by_role("link")).to_have_text(["Call Ava", "Call Brian"])
        await accessible(page)
        await look()
        await page.get_by_role("link", name="Call Brian").click()
        await expect(page).to_have_url(f"{center.origin}/{BANK}/")
        others = page.get_by_role("link", name="Call someone else")
        await expect(others).to_be_visible()
        await look()
        await page.get_by_role("button", name="Start call").click()
        await page.get_by_role("button", name="Talk to a person").click()
        await expect(page.locator("#state")).to_contain_text("An associate is on the way")
        await expect(others).to_be_hidden()  # leaving the page would end the call
        await look()
        await page.get_by_role("button", name="Hang up").click()
        await look()
        await others.click()
        await expect(page.locator(".center")).to_have_count(2)
        ours = {f"{center.origin}/", f"{center.origin}/{BANK}/", f"{center.origin}/retail-orders/", ""}
        assert {link for link in links if not link.startswith("tel:")} <= ours
        assert {path for path in loaded if "/api/" in path} == {"/api/companies", f"/{BANK}/api/config"}
        assert not re.search("staff|pages|desk|supervisor|admin|customers|assistant", " ".join(loaded))


async def test_a_single_business_answers_right_away(browser):
    async with running() as center, someone(browser) as page:
        await page.goto(center.origin)
        await expect(page.get_by_role("button", name="Start call")).to_be_visible()
        await expect(page.get_by_role("link", name="Call someone else")).to_be_hidden()


# ---- staff -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_tester_plays_both_sides_of_a_call(browser, scheme):
    async with (running(others=[BANK]) as center, someone(browser, DEBRA, color_scheme=scheme) as start):
        await start.goto(f"{center.origin}/staff")
        await expect(start.locator("#who")).to_have_text("Signed in as Debra Berger (Tester)")
        await expect(start.get_by_role("radio", name="Debra Berger")).to_be_checked()
        bank = start.locator(".center", has_text="Woodgrove Bank")
        names = bank.locator("b")
        await expect(names).to_have_text([f"{page}, no access" for page in (
            "Desk", "Supervisor", "Admin", "Customers", "Assistant")])
        for _ in range(5):
            await start.keyboard.press("Tab")
            if await start.evaluate("document.activeElement.type === 'radio'"):
                break
        await start.keyboard.press("ArrowDown")
        await expect(start.get_by_role("radio", name="Alex Wilber")).to_be_checked()
        await expect(names).to_have_text(["Desk", *(
            f"{page}, no access" for page in ("Supervisor", "Admin", "Customers", "Assistant"))])
        await accessible(start)
        await start.reload()  # the choice is in the address, so it survives
        await expect(start.get_by_role("radio", name="Alex Wilber")).to_be_checked()

        caller = await follow(start, start.get_by_role("link", name="call as a customer"))
        await expect(caller).to_have_url(f"{center.origin}/")
        await caller.get_by_role("link", name="Call Brian").click()
        await caller.get_by_role("button", name="Start call").click()
        await say(caller, "WB-61204")
        await caller.locator("#code").fill(CODE)
        await caller.get_by_role("button", name="Submit").click()
        await caller.get_by_role("button", name="Talk to a person").click()

        desk = await follow(start, bank.get_by_role("link", name="Desk"))
        await expect(desk.locator("header")).to_contain_text("Alex Wilber (test user), Woodgrove Bank")
        await desk.locator(".ticket").click()
        await desk.get_by_role("button", name="Take this call").click()
        await expect(caller.locator("#state")).to_have_text("You're talking with Alex Wilber")
        await desk.fill("#message", "Hi Adele, this is Alex.")
        await desk.keyboard.press("Enter")
        await expect(caller.locator(".captions")).to_contain_text("Hi Adele, this is Alex.")
        await expect(desk.get_by_role("navigation").get_by_role("link")).to_have_text(["", "Desk"])

        await start.get_by_text("Miriam Graham").click()
        board = await follow(start, bank.get_by_role("link", name="Supervisor"))
        await expect(board.locator("header")).to_contain_text("Miriam Graham (test user), Woodgrove Bank")
        await expect(board.locator("main")).to_contain_text("1 of 20 browser lines in use at all businesses together")
        shop = start.locator(".center", has_text="Adventure Works")
        other = await follow(start, shop.get_by_role("link", name="Supervisor"))
        await expect(other.locator("main")).to_contain_text("Nobody is on the line")
        await expect(board.locator("main")).not_to_contain_text("Nobody is on the line")
        await expect(other.get_by_role("link", name="Call as a customer")).to_have_attribute(
            "href", f"{center.origin}/retail-orders/")  # as nobody in particular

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
        await main.get_by_role("link", name="Start page").click()
        await expect(page.get_by_role("radio", name="Patti Fernandez")).to_be_checked()


@pytest.mark.parametrize(("person", "who", "pages"), [
    (KIM, "Kim Akers (Associate)", ["Desk"]),
    (SAM, "Sam Centrell (Supervisor)", ["Desk", "Supervisor", "Admin", "Assistant"]),
    (ALLAN, "Allan Deyoung (Admin)", ["Admin", "Customers", "Assistant"])])
async def test_staff_only_get_links_that_work_for_them(browser, person, who, pages):
    async with running(others=[BANK]) as center, someone(browser, person) as page:
        await page.goto(f"{center.origin}/staff")
        await expect(page.locator("#who")).to_have_text(f"Signed in as {who}")
        for company in ("Adventure Works", "Woodgrove Bank"):
            await expect(page.locator(".center", has_text=company).locator("b")).to_have_text(pages)
        await expect(page.locator("#people")).to_be_hidden()
        await expect(page.locator("#links")).to_have_text("Sign out")
        await accessible(page)


async def test_somebody_without_a_role_hears_how_to_get_one(browser):
    async with running(others=[BANK]) as center, someone(browser, PAT) as page:
        await page.goto(f"{center.origin}/staff")
        await expect(page.locator("#who")).to_have_text("Signed in as Pat Doe (no role)")
        await expect(page.get_by_role("main")).to_contain_text("Microsoft Entra admin center")
        await expect(page.locator(".center")).to_have_count(0)
        await accessible(page)


async def test_a_single_business_puts_its_name_on_the_start_page(browser):
    async with running(caller_access="off") as center, someone(browser, DEBRA) as page:
        await page.goto(center.origin)  # without calls from the browser, everybody who comes here is staff
        await expect(page).to_have_url(f"{center.origin}/staff")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Adventure Works")
        await page.get_by_text("Irvin Sayers").click()
        await expect(page.get_by_role("main")).not_to_contain_text("call as a customer")
        customers = await follow(page, page.get_by_role("link", name="Customers"))
        await expect(customers).to_have_url(f"{center.origin}/customers?as=irvin")
        await expect(customers.locator("main")).to_contain_text("Casey Jensen")


# ---- both ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/", "/staff?as=patti"])
async def test_nothing_is_cut_off_where_people_come_in(browser, path):
    async with running(others=EVERYBODY) as center, someone(browser, DEBRA) as page:
        for width in (320, 480, 700, 1000, 1440):
            await page.set_viewport_size({"width": width, "height": 700})
            await page.goto(center.origin + path)
            await expect(page.locator(".center")).to_have_count(4)
            assert await too_wide(page) + await broken_words(page) == [], width


@pytest.mark.parametrize(("path", "asks"), [("/", "**/api/companies"), ("/staff", "**/api/staff")])
async def test_an_entrance_can_be_tried_again(browser, path, asks):
    async with running(others=[BANK]) as center, someone(browser, DEBRA, expected="status of 500") as page:
        await page.route(asks, lambda route: route.fulfill(status=500, body="{}"))
        await page.goto(center.origin + path)
        await page.unroute(asks)
        await page.get_by_role("button", name="Try again").click()
        await expect(page.locator(".center")).to_have_count(2)
