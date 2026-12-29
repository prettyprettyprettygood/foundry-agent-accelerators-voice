"""The admin page in a real browser: the numbers, the charts, every call and one of them turn by turn, with axe-core."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from browsing import accessible, held, someone, too_wide
from conftest import ALLAN, KIM, PACKS, SAM
from playwright.async_api import Page, expect
from running import eventually, running
from traced import Traced, trace

from core.traces import COMPLETED, SENTIMENT, Score, Span

WIDE = {"width": 1440, "height": 900}


def tile(page: Page, name: str):
    return page.locator("#tiles > div", has_text=name)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_from_the_numbers_to_one_call_without_a_mouse(browser, scheme):
    async with running() as center, someone(browser, SAM, color_scheme=scheme, viewport=WIDE) as page:
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#notes")).to_contain_text("All of these calls are made up")
        for name in ("Resolution rate", "Resolved by Ava alone", "Task completed", "Positive sentiment"):
            await expect(tile(page, name)).to_contain_text(re.compile(r"\d\d%"))
        await expect(page.locator("#shown")).to_contain_text(re.compile(r"^1 to 50 of \d{3}$"))
        versions = page.locator("#versions")
        await expect(versions).to_contain_text("The last versions of the agentSample")
        await expect(versions.locator("tr", has_text="Resolution rate")).to_have_text(
            re.compile(r"^Resolution rate(\d\d%){3}$"))
        await accessible(page)

        slider, days = page.get_by_role("slider", name="Resolution rate"), page.locator(".chart .head span")
        await expect(days).to_have_text(["Last 30 days"] * 3)
        await slider.focus()
        for _ in range(7):
            await page.keyboard.press("ArrowLeft")
        day = await days.first.text_content()
        assert re.fullmatch(r"[A-Z][a-z]{2} \d+", day)
        await expect(days).to_have_text([day] * 3)
        in_words = re.compile(rf"^{day}: \d+ of \d+ finished calls \d+%$")
        await expect(slider).to_have_attribute("aria-valuetext", in_words)
        await page.keyboard.press("Tab")
        await expect(page.get_by_role("slider", name="Sentiment")).to_be_focused()
        await expect(days).to_have_text([day] * 3)
        await page.keyboard.press("Tab")
        await expect(days).to_have_text(["Last 30 days"] * 3)

        await page.get_by_label("Result").select_option("people")
        await page.locator("#filters [name=sentiment]").select_option("neutral")  # so that it has scores
        rows = page.locator("#rows tr")
        await expect(rows.filter(has_not_text="Resolved by people")).to_have_count(0)
        await expect(rows.filter(has_not_text="Neutral")).to_have_count(0)
        first = rows.locator(".link").first
        await first.press("Enter")
        dialog = page.get_by_role("dialog")
        await expect(dialog.locator("#turns")).to_contain_text("Turn 1")
        await expect(dialog.locator("#judged")).to_contain_text("A model read the conversation and gave these.")
        await expect(dialog.locator("#happened")).to_contain_text("A made-up call has no requests")
        await accessible(page)
        await page.keyboard.press("Escape")
        await expect(first).to_be_focused()


async def test_a_call_has_what_foundry_recorded_and_what_people_did(browser):
    traces = Traced()
    async with running(traces=traces) as center, someone(browser, SAM, viewport=WIDE) as page:
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.says("I'd like to speak to a person")
        waiting, = await center.ask(KIM, "GET", "/api/desk/queue")
        ticket = f"/api/desk/tickets/{waiting['id']}"
        await center.ask(KIM, "POST", f"{ticket}/claim")
        note = {"resolution": "completed", "note": "Sent a <b>new</b> one."}
        await center.ask(KIM, "POST", f"{ticket}/resolve", note)
        await caller.connection.close()
        call = await eventually(lambda: next((c for c in center.engine.calls.recent(1) if c["ended_at"]), None))
        center.engine.calls.edit(call["id"], lambda ended: ended["metrics"].update(failed_answers=1))
        found = trace(call["started_at"], conversation=call["conversation_id"], cost=.07, turns=2, version="3")
        traces.traces = [found]
        traces.judged = [Score(found.id, "", SENTIMENT, 2, False, why="Was <b>fed up</b>."),
                         Score(found.id, "", COMPLETED, 1, True, at="2026-06-15T14:00:00.000+00:00"),
                         Score(found.id, "", COMPLETED, 0, False, at="2026-06-15T13:00:00.000+00:00", person=True)]
        traces.spans = (Span("turn", "", 0, 2100, 900), Span("model", "gpt-realtime", 0, 2100, 410),
                        Span("turn", "", 9000, 700),
                        Span("tool", "lookup_records", 9300, 80, failed=True, error="timeout"))

        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#notes")).to_be_empty()
        await expect(tile(page, "Resolution rate")).to_contain_text("100%1 of 1 finished calls")
        await expect(tile(page, "Resolved by Ava alone")).to_contain_text("0%")
        await expect(tile(page, "Cost of a call")).to_contain_text("$0.07")
        await expect(page.locator("#reasons")).to_contain_text("Caller asked for a person1")
        await expect(page.locator("#versions")).to_be_hidden()  # there's nothing to compare it with
        row = page.locator("#rows tr")
        for text in ("AW-10427", "Resolved by people", "Negative", "Not completed", "Browser", "$0.07"):
            await expect(row).to_contain_text(text)
        await row.click()
        dialog = page.get_by_role("dialog")
        await expect(dialog.locator("#call-facts")).to_contain_text("Sent a <b>new</b> one.")
        await expect(dialog.locator("#call-facts")).to_contain_text("Failed answers1")
        await expect(dialog.locator("#turns")).to_contain_text("Turn 1")
        await expect(dialog.locator("#turns")).to_contain_text("Answered in 900 ms")
        await expect(dialog.locator(".turns li").last).to_have_text("lookup_recordsTimeout")
        await expect(dialog.locator("#judged")).to_contain_text("2 of 5Was <b>fed up</b>.")
        await expect(dialog.locator("#judged")).to_contain_text("Task completedNoA person gave this one.")
        await expect(dialog.locator("#happened")).to_contain_text("Caller verified")
        await expect(dialog.locator("#happened")).to_contain_text("Finished: Completed")
        link = dialog.get_by_role("link", name="Open in Azure")
        await expect(link).to_have_attribute("href", f"https://portal.azure.com/{found.id}")
        await accessible(page)


async def test_an_admin_sees_the_numbers_of_a_call_but_not_what_was_done_in_it(browser):
    async with running(traces=Traced()) as center, someone(browser, ALLAN) as page:  # a refused request fails the test
        await (await center.call()).hears()
        await page.goto(f"{center.base}/admin")
        await page.locator("#rows .link").click()
        await expect(page.locator("#call-facts")).to_contain_text("Call ")
        await expect(page.locator("#happened")).to_have_text(
            "Only a supervisor can see what was requested in this call, and who did what.")


async def test_a_call_that_is_still_going_on(browser):
    traces = Traced()
    async with running(traces=traces) as center, someone(browser, SAM) as page:
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await page.goto(f"{center.base}/admin")
        await expect(tile(page, "Calls").first).to_contain_text("1 right now")
        await expect(tile(page, "Resolution rate")).to_contain_text("–")
        await expect(page.locator("#rows")).to_contain_text("On the line now")
        await page.locator("#rows .link").click()
        dialog = page.get_by_role("dialog")
        await expect(dialog.locator("#turns")).to_contain_text("There's no trace of this call yet.")
        await expect(dialog.locator("#happened")).to_contain_text("Caller verified")
        await page.keyboard.press("Escape")

        call = next(iter(center.engine.calls.recent(1)))
        traces.traces = [trace(call["started_at"], 9, conversation=call["conversation_id"], closed=False, cost=.02)]
        traces.spans = Span("turn", "", 0, 2100, 900),
        await page.locator("#days").select_option("7")
        await expect(page.locator("#rows")).to_contain_text("On the line now")
        await expect(page.locator("#rows")).not_to_contain_text("$")
        await page.locator("#rows .link").click()
        await expect(dialog.locator("#turns")).to_contain_text("The call is still going on.")
        await expect(dialog.locator("#turns")).to_contain_text("Turn 1")
        await expect(dialog.locator("#call-facts")).to_contain_text("$0.02 so far")
        await expect(dialog.locator("#judged")).to_contain_text("Foundry only scores calls in which the caller spoke.")
        traces.spans += Span("transcript", "", 0, 300),
        await page.keyboard.press("Escape")
        await page.locator("#rows .link").click()
        await expect(dialog.locator("#judged")).to_have_text("ScoresThis call has no scores.")


async def test_nothing_in_the_dialog_is_about_the_call_before(browser):
    today = trace(datetime.now(UTC).isoformat(timespec="milliseconds"))
    async with running(traces=Traced([today])) as center, someone(browser, SAM) as page:
        await page.goto(f"{center.base}/admin")
        calls, happened = page.locator("#rows .link"), page.locator("#happened")
        await page.get_by_role("switch").check()
        await expect(calls).to_have_count(50)
        await calls.last.click()
        await expect(happened).to_have_text("A made-up call has no requests and no events.")
        await page.keyboard.press("Escape")
        await calls.first.click()
        await expect(happened).to_contain_text("This app has no record of the call")


async def test_it_says_what_is_missing_and_shows_the_rest(browser):
    traces = Traced([trace()])
    async with running(traces=traces) as center, someone(browser, SAM) as page:
        caller = await center.call()
        await caller.hears()
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#notes")).to_have_text(re.compile("^No call has a score yet.*SCORE_CALLS.*$"))
        assert not await page.get_by_role("switch").is_checked(), "nothing is made up where there are traces"
        traces.problem, traces.unread = "Application Insights didn't answer.", ("scores", "steps")
        await page.locator("#days").select_option("7")
        await expect(page.locator("#notes")).to_have_text(
            "Application Insights didn't answer. For now, the scores and step times of real calls are missing.")
        await expect(tile(page, "Positive sentiment")).to_have_text("Positive sentiment–Couldn't be read")
        await expect(tile(page, "Calls with errors")).to_contain_text("0% of all calls")
        await expect(page.locator("#steps")).to_contain_text("These times couldn't be read.")
        await expect(page.locator("#rows .link")).to_have_count(1)
        await accessible(page)

    async with running(demo=False) as center, someone(browser, SAM) as page:
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#notes")).to_contain_text("This app isn't connected to Application Insights")
        await expect(page.locator("#rows")).to_contain_text("No calls in this period.")
        await expect(page.locator("#made-up")).to_be_hidden()


async def test_a_slow_answer_never_belongs_to_another_period(browser):
    async with running() as center, someone(browser, SAM) as page:
        async with held(page, "**/api/admin/report?days=30*") as decided:
            await page.goto(f"{center.base}/admin")
            await decided.wait()
            await page.locator("#days").select_option("7")
            await expect(page.locator(".chart .head span").first).to_have_text("Last 7 days")
            shown = await page.locator("#shown").text_content()
        await expect(page.locator(".chart .head span").first).to_have_text("Last 7 days")
        await expect(page.locator("#shown")).to_have_text(shown)
        await expect(page.locator("#report")).not_to_have_attribute("aria-busy", "true")


async def test_after_an_error_the_page_still_says_what_its_numbers_are_about(browser):
    async with running() as center, someone(browser, SAM, expected="ERR_FAILED") as page:
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#rows .link")).to_have_count(50)
        await page.locator("#more").click()
        await expect(page.locator("#shown")).to_contain_text(re.compile("^51 to 100 "))
        await page.route("**/api/admin/report?days=7*", lambda route: route.abort())
        await page.locator("#days").select_option("7")
        await expect(page.locator("#toasts")).to_contain_text("The call center can't be reached.")
        await expect(page.locator("#days")).to_have_value("30")
        await expect(page.locator(".chart .head span").first).to_have_text("Last 30 days")
        await expect(page.locator("#report")).not_to_have_attribute("aria-busy", "true")
        await page.locator("#more").click()
        await expect(page.locator("#shown")).to_contain_text(re.compile("^101 to 150 "))


async def test_what_somebody_picked_stays_when_the_page_counts_again(browser):
    async with running() as center, someone(browser, SAM) as page:
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#rows .link")).to_have_count(50)
        async with held(page, "**/api/admin/calls") as decided:
            await page.locator("#more").click()
            await decided.wait()
            async with page.expect_response("**/api/admin/calls"):
                await page.locator("#refresh").click()  # this list is there before the one that was asked for earlier
        await expect(page.locator("#shown")).to_contain_text(re.compile("^51 to 100 "))

        slider, day = page.get_by_role("slider", name="Calls"), page.locator(".chart .head span").first
        await slider.focus()
        for _ in range(3):
            await page.keyboard.press("ArrowLeft")
        picked = await day.text_content()
        await page.locator("#days").select_option("7")
        await expect(slider).to_have_attribute("max", "6")
        await expect(slider).to_be_focused()
        await expect(day).to_have_text(picked)

        await page.locator("#days").select_option("1")
        await expect(day).to_have_text(re.compile(r"^[A-Z][a-z]{2} \d+ [AP]M$"))
        first, _, last = await page.locator(".chart .axis").first.locator("span").all_text_contents()
        assert first != last, "24 hours end at the hour at which they began"


async def test_every_call_is_on_one_of_the_pages(browser):
    async with running() as center, someone(browser, SAM) as page:
        addresses = []
        page.on("request", lambda request: addresses.append(request.url))
        await page.goto(f"{center.base}/admin")
        await page.locator("#days").select_option("7")
        await expect(page.locator(".chart .head span").first).to_have_text("Last 7 days")
        total = int((await page.locator("#shown").text_content()).split()[-1])
        seen = await page.locator("#rows .link").evaluate_all("all => all.map((each) => each.dataset.key)")
        while await page.locator("#more").is_enabled():
            await page.locator("#more").click()
            await expect(page.locator("#shown")).to_contain_text(re.compile(rf"^{len(seen) + 1} to "))
            await expect(page.locator("#every")).to_be_focused()
            seen += await page.locator("#rows .link").evaluate_all("all => all.map((each) => each.dataset.key)")
        assert len(seen) == len(set(seen)) == total
        await page.get_by_role("searchbox").fill(seen[-1])
        await expect(page.locator("#shown")).to_have_text("1 call")
        assert not any(seen[-1] in address for address in addresses), "logs keep them, and people search for accounts"
        await page.get_by_role("searchbox").fill("nothing like that")
        await expect(page.locator("#rows")).to_contain_text("No calls like that in this period.")


@pytest.mark.parametrize("pack", PACKS)
async def test_nothing_is_cut_off_on_any_screen(browser, pack):
    async with running(scenario=pack) as center, someone(browser, SAM) as page:
        await page.goto(f"{center.base}/admin")
        await expect(page.locator("#rows .link")).to_have_count(50)
        for width in (1440, 1100, 800, 375):
            await page.set_viewport_size({"width": width, "height": 800})
            assert await too_wide(page) == [], width
            await page.locator("#rows .link").first.click()
            await expect(page.locator("#turns")).to_contain_text("Turn 1")
            assert await too_wide(page) == [], f"the dialog at {width}"
            await page.keyboard.press("Escape")
