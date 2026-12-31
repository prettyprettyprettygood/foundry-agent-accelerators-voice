"""The customers page in a real browser: who can call, what's known about them, and every way to change that."""

from __future__ import annotations

import re
import shutil
from random import Random

import pytest
from browsing import accessible, held, someone, too_wide
from conftest import ALLAN, PACKS, ROOT
from made_up import made_up
from own_system import OurSystem
from playwright.async_api import Locator, Page, expect
from running import running, signed_in_as

from core.pack import load
from core.people import User

WIDE = {"width": 1440, "height": 900}
CASEY, MORGAN, HELMET = "AW-10427", "AW-20981", "SO-48215"
JONI = {"name": "Joni Sherman", "addresses": {"home": "1 Elm Street, Redmond"}}
BELL = {"kind": "order", "id": "SO-90001", "date": "2026-06-12", "status": "processing", "arrives": "2026-06-18",
        "total": 12, "items": [{"name": "brass bell", "price": 12}], "ship_to": "home", "payment": "a gift card"}
LEE = User("grace", "Lee Gu", frozenset({"Admin"}))
PAIR = [{"name": name, "label": label, "input": "text"} for name, label in (("name", "Name"), ("text", "Details"))]


def button(page: Page | Locator, name: str) -> Locator:
    return page.get_by_role("button", name=name, exact=True)


async def choose(page: Page, base: str, name: str) -> None:
    await page.goto(f"{base}/customers")
    await page.locator("#people .ticket", has_text=name).click()
    await expect(page.locator("#one h2")).to_have_text(name)


async def finish(page: Page) -> None:
    """Whatever the dialog asks for is filled in now."""
    await page.locator("dialog .btn.primary").click()
    await expect(page.locator("dialog")).to_have_count(0)


async def enter(parts: Locator, fields: list[dict], values: dict) -> None:
    """Fills in a form. Its parts come in the order of the fields."""
    await expect(parts).to_have_count(len(fields))
    for index, field in enumerate(fields):
        part, value = parts.nth(index), values.get(field["name"])
        await expect(part).to_contain_text(field["label"])
        match field["input"]:
            case _ if value is None:
                continue
            case "choice":
                await part.locator("select").select_option(value)
            case "choices":
                for each in value:
                    await part.locator(f"input[value={each}]").check()
            case "check":
                await part.locator("input").set_checked(value)
            case "list":
                await part.locator("textarea").fill("\n".join(value))
            case "pairs":
                await enter_all(part, PAIR, [{"name": name, "text": text} for name, text in value.items()])
            case "rows":
                await enter_all(part, field["fields"], value)
            case _:
                await part.locator("input, textarea").fill(str(value))


async def enter_all(part: Locator, fields: list[dict], entries: list[dict]) -> None:
    for index, entry in enumerate(entries):
        if await part.locator(".one").count() == index:
            await part.get_by_role("button", name=re.compile("^Add to ")).click()
        await enter(part.locator(".one").nth(index).locator("> :not(button)"), fields, entry)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_new_customer_can_call_a_minute_later(browser, scheme):
    """And whoever added them never touched a mouse."""
    async with running() as center, someone(browser, ALLAN, color_scheme=scheme, viewport=WIDE) as page:
        await page.goto(f"{center.base}/customers")
        one, dialog = page.locator("#one"), page.get_by_role("dialog")
        await expect(one).to_contain_text("Nobody has changed anything yet. Choose a customer to see their records")
        await expect(page.locator("#count")).to_have_text("3")
        await accessible(page)

        async def type_in(*what: str) -> None:
            for text in what:
                await page.keyboard.type(text)
                await page.keyboard.press("Tab")

        await button(page, "New customer").press("Enter")
        await expect(dialog).to_contain_text("They get a code for the phone.")
        await accessible(page)
        await type_in("", "Joni Sherman", "+1 555 0163", "home")
        await page.keyboard.type("1 Elm Street, Redmond")
        await page.keyboard.press("Enter")
        await expect(dialog).to_contain_text("The code for Joni Sherman")
        await accessible(page)
        code = await dialog.locator(".secret").text_content()
        assert re.fullmatch(r"\d{6}", code)
        await page.keyboard.press("Enter")
        await expect(dialog).to_have_count(0)
        await expect(button(page, "New customer")).to_be_focused()
        await expect(one.locator("h2")).to_have_text("Joni Sherman")
        await expect(page.locator("#people [aria-current]")).to_contain_text("Joni Sherman")
        await expect(page.locator("#count")).to_have_text("4")

        add = button(page, "Add an order")
        await add.press("Enter")
        await accessible(page)
        await type_in("SO-90001")
        await dialog.get_by_label("Ordered on").fill("2026-06-12")
        await dialog.get_by_label("Status").select_option("processing")
        bell = dialog.get_by_role("group", name="Items, no. 1")
        await bell.get_by_label("Name").fill("brass bell")
        await bell.get_by_label("Price").fill("12")
        await dialog.get_by_label("Total in dollars").fill("12")
        await dialog.get_by_label("Expected on").fill("2026-06-18")
        await dialog.get_by_label("Going to").fill("home")
        await dialog.get_by_label("Paid with").fill("Visa ending in 4242")
        await page.keyboard.press("Enter")
        await expect(dialog).to_have_count(0)
        await expect(add).to_be_focused()
        await expect(page.locator("#toasts")).to_contain_text("Saved. The assistant knows it from now on.")
        order = one.locator(".item")
        for text in ("SO-90001", "Ava says: “Order SO-90001, the brass bell, is being prepared", "brass bell, $12",
                     "Ordered onJun 12, 2026", "Paid withVisa ending in 4242"):
            await expect(order).to_contain_text(text)
        await accessible(page)

        caller = await center.call()
        await caller.hears()
        number = (await one.locator(".mute").first.text_content()).strip()
        assert "Joni" in await caller.verify(number, code)
        assert "brass bell" in await caller.says("Where is my order SO-90001?")

        await page.reload()
        await expect(one.locator(".trail li")).to_have_text([
            re.compile(f"{number}: added SO-90001, by Allan Deyoung$"),
            re.compile(f"{number}: new customer, by Allan Deyoung$")])
        assert code not in await page.content()
        await accessible(page)
        await one.get_by_role("button", name=number).first.press("Enter")
        await expect(one.locator("h2")).to_have_text("Joni Sherman")
        await expect(one.locator(".trail")).to_have_text(re.compile("SO-90001, by Allan Deyoung$"))


@pytest.mark.parametrize("pack", PACKS)
async def test_a_form_keeps_everything_that_is_entered(browser, pack):
    """Two of each kind with whatever its class allows, and both once more, saved as they are."""
    chance = Random(pack)
    async with running(scenario=pack) as center, someone(browser, ALLAN, viewport=WIDE) as page:
        loaded, form = center.engine.pack, page.locator("dialog .fields > *")
        forms = (await center.ask(ALLAN, "GET", "/api/customers"))["forms"]
        await page.goto(f"{center.base}/customers")
        await page.locator("#new").click()
        number = re.sub(r"\d", "9", loaded.meta["account"]["example"])
        person = made_up(loaded.models.CUSTOMER, chance, loaded.today(), id=number)
        await enter(form, forms["customer"], person)
        await button(page, "Add").last.click()
        await button(page, "Done").click()
        made = {}
        for kind, shape in loaded.kinds.items():
            for number in (f"{shape.example}8", f"{shape.example}9"):
                made[number] = made_up(shape, chance, loaded.today(), id=number)
                label, fields = forms["records"][kind]["label"], forms["records"][kind]["fields"]
                await page.get_by_role("button", name=re.compile(f"^Add an? {label}$", re.IGNORECASE)).click()
                await enter(form, fields, made[number])
                await finish(page)

        async def stored() -> dict:
            return await center.ask(ALLAN, "POST", "/api/customers/open", {"number": person["id"]})

        before = await stored()
        assert before["customer"] == person
        assert {each["record"]["id"]: each["record"] for each in before["records"]} == made
        await expect(page.locator("#one .item")).to_have_count(len(made))
        for edit in await page.locator("#one").get_by_role("button", name=re.compile("^Edit")).all():
            await edit.click()
            await finish(page)
        assert await stored() == before

        for width in (1440, 1100, 800, 375):
            await page.set_viewport_size({"width": width, "height": 800})
            assert await too_wide(page) == [], width
            for number in made:
                await button(page, f"Edit {forms['records'][made[number]['kind']]['label'].lower()} {number}").click()
                assert await too_wide(page) == [], f"the form for {number} at {width}"
                await page.keyboard.press("Escape")


async def test_a_mistake_is_explained_and_what_was_typed_stays(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE, expected="status of 422") as page:
        await choose(page, center.base, "Casey Jensen")
        problem, dialog = page.get_by_role("alert"), page.get_by_role("dialog")
        await button(page, f"Edit order {HELMET}").click()
        await dialog.get_by_label("Status").select_option("delivered")
        await dialog.get_by_label("Total in dollars").fill("91.50")
        await button(page, "Save").click()
        await expect(problem).to_have_text("A delivered order needs the day it was delivered.")
        await expect(dialog.get_by_label("Total in dollars")).to_have_value("91.50")
        await accessible(page)
        await dialog.get_by_label("Delivered on").fill("2026-06-15")
        await finish(page)
        await expect(page.locator("#one .item", has_text=HELMET)).to_contain_text("Total$91.50")

        await button(page, "Edit").click()
        await button(page, "Add to saved addresses").click()
        third = page.get_by_role("group", name="Saved addresses, no. 3")
        await expect(third.get_by_label("Name")).to_be_focused()
        await third.get_by_label("Name").fill("home")
        await third.get_by_label("Details").fill("7 Oak Street")
        await button(page, "Save").click()
        await expect(problem).to_have_text("Saved addresses: two of them have the same name.")
        await button(third, "Remove").click()
        await expect(button(page, "Add to saved addresses")).to_be_focused()
        await finish(page)


async def test_a_half_filled_form_outlives_the_sign_in(browser):
    async with running() as center, someone(browser, ALLAN, expected="401", viewport=WIDE) as page:
        await page.context.route("**/.auth/**", lambda route: route.fulfill(body="Sign in"))
        dialog = page.get_by_role("dialog")
        await choose(page, center.base, "Casey Jensen")
        await button(page, "Edit").first.click()
        await dialog.get_by_label("Name", exact=True).first.fill("Casey Jensen-Lee")
        await page.context.set_extra_http_headers({})
        await button(dialog, "Save").click()
        await expect(dialog).to_contain_text("You need to sign in again. Open the sign-in page in a new tab, then try")
        await page.context.set_extra_http_headers(signed_in_as(ALLAN))
        await button(dialog, "Save").click()
        await expect(page.locator("#one h2")).to_have_text("Casey Jensen-Lee")

        await page.context.set_extra_http_headers({})
        await page.locator("#people .ticket", has_text="Morgan Lee").click()
        await expect(page).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=%2Fcustomers"))


async def test_nobody_overwrites_what_happened_in_the_meantime(browser):
    """The caller cancels the order while an admin has its form open."""
    async with running() as center, someone(browser, ALLAN, viewport=WIDE, expected="status of 409") as page:
        await choose(page, center.base, "Casey Jensen")
        order = page.locator("#one .item", has_text=HELMET)
        await button(page, f"Edit order {HELMET}").click()
        await page.get_by_label("Paid with").fill("a gift card")

        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.says(f"Please cancel order {HELMET}")
        await caller.says("Yes")
        await button(page, "Save").click()
        await expect(page.get_by_role("alert")).to_contain_text("Someone else changed this in the meantime.")
        await expect(order).to_contain_text("StatusCancelled")
        await button(page, "Cancel").click()

        await button(page, f"Edit order {HELMET}").click()
        await expect(page.get_by_label("Status")).to_have_value("cancelled")
        await page.get_by_label("Paid with").fill("a gift card")
        await finish(page)
        await expect(order).to_contain_text("Paid witha gift card")
        await expect(page.locator("#one .trail li")).to_have_text([
            re.compile(f"{HELMET}, by Allan Deyoung$"), re.compile(f"{HELMET}, by Ava, on a call$")])


async def test_sample_customers_can_change_but_not_disappear(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE) as page:
        await center.ask(LEE, "POST", "/api/customers", {"customer": JONI})
        await choose(page, center.base, "Casey Jensen")
        one = page.locator("#one")
        await expect(one).to_contain_text("Everyone who tries this demo can call as this person")
        for name in ("New code", "Delete"):
            await expect(button(one, name)).to_have_count(0)
        await button(page, "Edit").click()
        await page.get_by_label("Name", exact=True).first.fill("Casey Jensen-Bell")
        await finish(page)
        await expect(one.locator("h2")).to_have_text("Casey Jensen-Bell")
        await button(page, f"Delete order {HELMET}").click()
        await finish(page)
        order = one.locator(".item", has_text=HELMET)
        await expect(order).to_have_count(0)

        await button(page, "Put the sample data back").click()
        await accessible(page)
        await finish(page)
        await expect(one.locator("h2")).to_have_text("Casey Jensen")
        await expect(order).to_have_count(1)
        await expect(page.locator("#people .ticket")).to_have_text([
            re.compile("Casey Jensen"), re.compile("Joni Sherman"), re.compile("Morgan Lee"), re.compile("Priya Nair")])


async def test_a_lost_code_is_replaced_and_a_customer_can_go(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE) as page:
        added = await center.ask(LEE, "POST", "/api/customers", {"customer": JONI, "records": [BELL]})
        number, old = added["customer"]["id"], added["code"]
        await choose(page, center.base, "Joni Sherman")
        await button(page, "New code").click()
        await expect(page.get_by_role("dialog")).to_contain_text("The old one stops working right away.")
        async with held(page, "**/customers/code") as decided:
            await button(page, "Give a new code").click()
            await decided.wait()
            await page.keyboard.press("Escape")  # nobody can look the code up later, so it's shown in any case
            await expect(page.get_by_role("dialog")).to_have_count(0)
        new = await page.locator(".secret").text_content()
        await button(page, "Done").click()
        await expect(button(page, "New code")).to_be_focused()
        caller = await center.call()
        await caller.hears()
        await caller.send("text", text=number)
        await caller.until("keypad", open=True)
        await caller.send("code", code=old)
        assert "Joni" not in await caller.hears()
        await caller.send("code", code=new)
        assert "Joni" in await caller.hears()

        await button(page, "Delete").click()
        await expect(page.get_by_role("dialog")).to_contain_text("This also deletes 1 record.")
        await finish(page)
        await expect(page.locator("#people .ticket")).to_have_count(3)
        gone = page.locator("#one .trail li").first
        await expect(gone).to_have_text(re.compile(f"{number}: deleted, with all records, by Allan Deyoung$"))
        await expect(gone.get_by_role("button")).to_have_count(0)
        await expect(page.locator("#one")).to_be_focused()


async def test_the_one_you_need_among_many(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE) as page:
        for number in range(101, 251):
            center.engine.records.add({"id": f"AW-55{number}", "name": f"Customer {number}", "addresses": {}}, None, [
                {"id": f"SO-55{number}", "kind": "order", "date": "2026-06-12", "status": "delivered", "items": []}])
        addresses, people = [], page.locator("#people .ticket")
        page.on("request", lambda request: addresses.append(request.url))
        await page.goto(f"{center.base}/customers")
        await expect(people).to_have_count(100)
        await expect(page.locator("#more")).to_have_text("These are the first 100. Search for the one you need.")
        await page.get_by_role("searchbox").fill("aw 55 142")
        await expect(people).to_have_text([re.compile("Customer 142.*No code")])
        await expect(page.locator("#count")).to_have_text("1 of 153")
        await expect(page.locator("#more")).to_be_hidden()
        await people.click()
        shown = page.locator("#one")
        await expect(shown).to_contain_text("Delete them, then add them again.")
        await expect(shown).to_contain_text("SO-55142")
        await expect(shown.get_by_role("button")).to_have_text(["Delete"])
        await page.get_by_role("searchbox").fill("nobody like that")
        await expect(page.locator("#people")).to_have_text("Nobody fits that.")
        assert not any("142" in address for address in addresses), "logs and traces keep them"


async def test_an_admin_can_work_although_the_first_search_failed(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE, expected="status of 503") as page:
        away = {"status": 503, "json": {"detail": "Storage is away."}}
        await page.route("**/api/customers/search", lambda route: route.fulfill(**away), times=1)
        await page.goto(f"{center.base}/customers")
        await expect(page.locator("#toasts")).to_contain_text("Storage is away.")
        await button(page, "New customer").click()
        for box, text in (("Name", "Joni Sherman"), ("Details", "1 Elm Street, Redmond")):
            await page.get_by_label(box, exact=True).first.fill(text)
        await page.get_by_label("Name", exact=True).last.fill("home")
        await button(page, "Add").click()
        await expect(page.get_by_role("dialog")).to_contain_text("The code for Joni Sherman")
        await button(page, "Done").click()
        await expect(page.locator("#people .ticket")).to_have_count(4)


async def test_a_late_answer_never_replaces_a_newer_one(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE) as page:
        await page.clock.install()
        await page.goto(f"{center.base}/customers")
        name = page.locator("#one h2")
        async with held(page, "**/api/customers/open") as decided:
            await page.locator("#people .ticket", has_text="Casey").click()
            await decided.wait()
            await page.locator("#people .ticket", has_text="Morgan").click()
            await expect(name).to_have_text("Morgan Lee")
        await expect(name).to_have_text("Morgan Lee")

        async with held(page, "**/api/customers/open") as decided:
            await page.clock.fast_forward(15_000)  # the page looks again by itself
            await decided.wait()
            await button(page, "Edit").click()
            await page.get_by_label("Name", exact=True).first.fill("Morgan Lee-Bell")
            await finish(page)
            await expect(name).to_have_text("Morgan Lee-Bell")
        await expect(name).to_have_text("Morgan Lee-Bell")


async def test_the_page_follows_what_others_do(browser):
    async with running() as center, someone(browser, ALLAN, viewport=WIDE, expected="status of 404") as page:
        await page.clock.install()
        number = (await center.ask(LEE, "POST", "/api/customers", {"customer": JONI}))["customer"]["id"]
        await choose(page, center.base, "Joni Sherman")
        await center.ask(LEE, "POST", "/api/customers/records", {"number": number, "record": BELL})
        await page.clock.fast_forward(15_000)
        await expect(page.locator("#one")).to_contain_text("brass bell")
        await center.ask(LEE, "POST", "/api/customers/delete", {"number": number})
        await page.clock.fast_forward(15_000)
        await expect(page.locator("#toasts")).to_contain_text("There's no customer with that number.")
        last = page.locator("#one .trail li").first
        await expect(last).to_contain_text(f"{number}: deleted, with all records, by Lee Gu")
        await expect(page.locator("#people .ticket")).to_have_count(3)


async def test_a_time_of_day_and_any_number_can_be_filled_in(browser, tmp_path):
    """None of our scenarios has them, but yours may."""
    shop = shutil.copytree(ROOT / "scenarios" / "retail-orders", tmp_path / "retail-orders")
    models, last = (shop / "models.py").read_text(encoding="utf-8"), "    refund: Money | None = None\n"
    assert models.count(last) == 1
    models = models.replace(last, f"{last}    pickup: Moment | None = None\n    kilos: float | None = None\n")
    (shop / "models.py").write_text(models.replace("Day, Money", "Day, Moment, Money"), encoding="utf-8")
    async with running(scenario=load("retail-orders", root=tmp_path)) as center:
        async with someone(browser, ALLAN, viewport=WIDE) as page:
            await choose(page, center.base, "Casey Jensen")
            for pickup, kilos in (("2027-01-04T15:30", "0.625"), ("2027-01-05T09:00", "2")):
                await button(page, f"Edit order {HELMET}").click()
                await page.get_by_label("Pickup (optional)").fill(pickup)
                await page.get_by_label("Kilos (optional)").fill(kilos)
                await finish(page)
                order = center.engine.records.find(CASEY, HELMET)
                assert (order["pickup"], order["kilos"]) == (pickup, float(kilos))
            helmet = page.locator("#one .item", has_text=HELMET)
            await expect(helmet).to_contain_text(re.compile(r"PickupJan 5, 2027, 9:00\sAM"))
            await expect(helmet).to_contain_text("Kilos2")


async def test_a_record_that_the_rules_choke_on_stands_out(browser, monkeypatch):
    """That happens when somebody changes rules.py and forgets about the records that are already there."""
    async with running() as center, someone(browser, ALLAN, viewport=WIDE) as page:
        rules = center.engine.pack.rules

        def picky(record, context, summarize=rules.summarize):
            return None if record["id"] == HELMET and record["warranty"] else summarize(record, context)
        monkeypatch.setattr(rules, "summarize", picky)
        await choose(page, center.base, "Casey Jensen")
        broken = page.locator("#one .item[data-tone=bad]")
        await expect(broken).to_contain_text(HELMET)
        await expect(broken).to_contain_text("The scenario's rules can't work with this record.")
        await expect(page.locator("#one .item:not([data-tone=bad])")).to_have_count(2)
        await accessible(page)


async def test_customers_in_your_own_system_are_changed_there(browser, tmp_path):
    ours = OurSystem(tmp_path / "shop.db")
    async with running(records=ours, demo=False) as center, someone(browser, ALLAN, viewport=WIDE) as page:
        await page.goto(f"{center.base}/customers")
        main = page.get_by_role("main")
        await expect(main).to_have_text("The customers are in your own system, and that's where you change them.")
        await accessible(page)
