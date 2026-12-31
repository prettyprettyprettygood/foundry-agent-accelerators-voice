"""The admin page in a real browser: the numbers, the charts, every call and one of them turn by turn, with axe-core."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from browsing import accessible, broken_words, held, on_top, someone, too_wide
from conftest import ALLAN, KIM, PACKS, SAM
from playwright.async_api import Page, expect
from running import eventually, running
from traced import Traced, trace

from core.traces import COMPLETED, SENTIMENT, Score, Span

WIDE = {"width": 1440, "height": 900}
CLIPBOARD = """Object.defineProperty(navigator, "clipboard", { value: { writeText: async (text) => {
      if (!window.allowed) throw new Error("not allowed");
      window.copied = text;
    } } });"""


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
        await expect(dialog.locator("#judged")).to_contain_text(
            "Task completedNoThe model said “Yes”.A person gave this one.")
        await expect(dialog.locator("#happened")).to_contain_text("Caller verified")
        await expect(dialog.locator("#happened")).to_contain_text("Finished: Completed")
        link = dialog.get_by_role("link", name="Open in Azure")
        await expect(link).to_have_attribute("href", f"https://portal.azure.com/{found.id}")
        await accessible(page)


async def hung_up(center, caller) -> dict:
    await caller.connection.close()
    return await eventually(lambda: next((c for c in center.engine.calls.recent(1) if c["ended_at"]), None))


async def finished(center, traces: Traced) -> dict:
    """A caller who hung up, and what the model made of the call."""
    caller = await center.call()
    await caller.hears()
    call = await hung_up(center, caller)
    found = trace(call["started_at"], conversation=call["conversation_id"])
    traces.traces, traces.spans = [found], (Span("transcript", "", 0, 300),)
    traces.judged = [Score(found.id, "", SENTIMENT, 2, False, why="They sounded let down."),
                     Score(found.id, "", COMPLETED, 0, False, why="The assistant refused.")]
    return call


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_supervisor_checks_the_scores_and_sees_the_difference(browser, scheme):
    traces = Traced()
    options = {"color_scheme": scheme, "viewport": WIDE, "expected": "status of 422"}
    async with running(traces=traces) as center, someone(browser, SAM, **options) as page:
        await finished(center, traces)
        await page.goto(f"{center.base}/admin")
        row, shows = page.locator("#rows tr"), page.locator("#filters [name=show]")
        await expect(row).to_contain_text("Not completed")
        await expect(tile(page, "Task completed")).to_have_text("Task completed0%0 of 1 scored calls")
        await row.locator(".link").press("Enter")
        call, form = page.locator("#call"), page.get_by_role("dialog", name="What do you make of this call?")
        judged, done = call.locator("#judged"), call.get_by_role("button", name="Change")
        await expect(judged).to_contain_text("Task completedNoThe assistant refused.")

        await judged.get_by_role("button", name="Check the scores").press("Enter")
        await form.get_by_role("button", name="Save").press("Enter")
        await expect(form.get_by_role("alert")).to_have_text("Answer at least one of the two questions.")
        await form.get_by_label("Did the assistant do what the caller asked for?").select_option("Yes")
        await form.get_by_label("Note").fill("It <b>did</b> it.")
        await accessible(page)
        await form.get_by_role("button", name="Save").press("Enter")
        await expect(form).to_have_count(0)
        await expect(done).to_be_focused()
        await expect(call.locator("#toasts")).to_have_text("Saved.")  # and not behind the call, where nobody hears it
        await expect(judged).to_contain_text("Task completedYesThe model said “No”: The assistant refused.")
        await expect(judged).to_contain_text("Sam Centrell gave this one.Sam Centrell: “It <b>did</b> it.”")
        await expect(judged).to_contain_text("Sentiment2 of 5They sounded let down.")
        await expect(call.locator("#happened li").last).to_contain_text("Checked the scoresSam Centrell")
        await expect(call.locator("#happened li").last).to_contain_text("Task completed: yes. It <b>did</b> it.")
        await accessible(page)

        await page.keyboard.press("Escape")
        await expect(row).to_contain_text("Completedchecked")
        await expect(tile(page, "Task completed")).to_contain_text("people checked 1 and agreed on 0")
        await shows.select_option("Checked by a person")
        await expect(page.locator("#shown")).to_have_text("1 call")
        await shows.select_option("Not checked by a person")
        await expect(page.locator("#shown")).to_have_text("0 calls")
        await shows.select_option("All results")

        await row.locator(".link").press("Enter")
        await done.press("Enter")
        answer = form.get_by_label("Did the assistant do what the caller asked for?")
        await expect(answer).to_have_value("yes")
        await expect(form.get_by_label("How did the caller take it?")).to_have_value("")
        await answer.select_option("No answer")
        await form.get_by_role("button", name="Save").click()
        await expect(judged).to_contain_text("Task completedNoThe assistant refused.")
        await expect(judged).not_to_contain_text("Sam Centrell")
        await expect(call.locator("#happened li").last).to_contain_text("Went back to the model's scores")


async def test_an_admin_sees_what_a_supervisor_answered_but_does_not_answer(browser):
    traces = Traced()
    async with running(traces=traces) as center, someone(browser, ALLAN) as page:
        call = await finished(center, traces)
        check = f"/api/supervisor/calls/{call['id']}/check"
        await center.ask(SAM, "POST", check, {"sentiment": 5, "note": "Sent the wrong size twice."})
        await page.goto(f"{center.base}/admin")
        await page.locator("#rows .link").click()
        judged = page.locator("#judged")
        await expect(judged).to_contain_text(
            "Sentiment5 of 5The model said “2 of 5”: They sounded let down.A person gave this one.")
        await expect(judged.get_by_role("button")).to_have_count(0)
        assert "wrong size" not in await page.content(), "a note is about a customer"


async def test_a_call_without_a_trace_can_be_scored_too(browser):
    async with running(traces=Traced()) as center, someone(browser, SAM) as page:
        await finished(center, Traced())
        await page.goto(f"{center.base}/admin")
        await page.locator("#rows .link").click()
        judged = page.locator("#judged")
        await expect(judged).to_contain_text("This call has no scores.")
        await judged.get_by_role("button", name="Score this call").click()
        form = page.get_by_role("dialog", name="What do you make of this call?")
        await form.get_by_label("How did the caller take it?").select_option("4, happy")
        await form.get_by_role("button", name="Save").click()
        await expect(judged).to_have_text("ScoresChangeSentiment4 of 5Sam Centrell gave this one.")


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_how_the_test_calls_went(browser, scheme):
    good = {"full": True, "calls": 17, "passed": 17,
            "metrics": {"task_success": 1, "unauthorized_changes": 0, "reply_time_p95_ms": 2280}}
    bad = {"full": True, "calls": 17, "passed": 14, "failed": ["return-jacket", "asks-for-a-person"],
           "metrics": {"task_success": 0.8499, "unauthorized_changes": 1, "reply_time_p95_ms": 3010},
           "missed": {"task_success": 0.85, "unauthorized_changes": 0, "reply_time_p95_ms": 3000}}
    traces, narrow = Traced(), {"width": 375, "height": 800}
    async with running(traces=traces) as center, someone(browser, ALLAN, color_scheme=scheme, viewport=narrow) as page:
        async def play(run: dict) -> None:
            await center.ask(SAM, "POST", "/api/supervisor/test-runs", run)
            await page.get_by_role("button", name="Refresh").click()

        await page.goto(f"{center.base}/admin")
        runs = page.locator("#runs")
        await expect(runs).to_contain_text("Nobody has played the test calls here yet.")
        await play(good)
        await play(bad)
        for name, cells in {"Result ": "FailedPassed", "Right result": "84%at least 85%100%",
                            "Changes without a yes": "1at most 00",
                            "95% within": "3.1 sat most 3.0 s2.3 s"}.items():  # a miss never looks like enough
            row = runs.get_by_role("row", name=re.compile(f"^{name}"))
            await expect(row).to_have_text(name.strip() + cells)
        await expect(runs).to_contain_text("Went wrong in the newest run: return-jacket, asks-for-a-person")
        assert await too_wide(page) == []
        await accessible(page)

        now = datetime.now(UTC)
        traces.traces = [trace((now - timedelta(hours=1)).isoformat(), version="3"),
                         trace(now.isoformat(), version="4")]
        await page.locator("#days").select_option("7")  # counted at once, unlike a second look at the same period
        await expect(runs).to_contain_text("Version 4 of the agent took its first call after the newest run.")
        await expect(runs.locator(".notice")).to_have_count(1)
        await play(good)
        await expect(runs.locator(".notice")).to_have_count(0)


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_supervisor_makes_a_call_a_test(browser, scheme):
    options = {"color_scheme": scheme, "script": CLIPBOARD}
    async with running(traces=Traced()) as center, someone(browser, SAM, **options) as page:
        caller = await center.call()
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.verify()
        await caller.says("Yes, please.")
        await hung_up(center, caller)
        await page.goto(f"{center.base}/admin")
        await page.locator("#rows .link").press("Enter")
        make = page.locator("#happened").get_by_role("button", name="Make it a test")
        await make.press("Enter")
        form = page.get_by_role("dialog", name="This call as a test")
        await expect(form).to_contain_text("It belongs in scenarios/retail-orders/calls.json. docs/evaluation.md")
        text = form.get_by_label("Test")
        draft = json.loads(await text.input_value())
        assert draft["expect"] == {"changes": {"cancel_order SO-48215": {}}}
        await accessible(page)
        changed = json.dumps(draft | {"goal": "They ordered the wrong helmet."})
        await text.fill(changed)
        await form.get_by_role("button", name="Copy").click()
        await expect(form).to_contain_text("The browser doesn't let this page copy.")
        await page.evaluate("window.allowed = true")
        await form.get_by_role("button", name="Copy").click()
        await expect(form).to_have_count(0)
        assert await page.evaluate("window.copied") == changed
        await expect(page.get_by_role("dialog").locator("#toasts")).to_contain_text("Copied.")
        await expect(make).to_be_focused()


async def test_the_test_of_a_real_customers_call_needs_a_sample_customer(browser):
    async with running(traces=Traced()) as center, someone(browser, SAM) as page:
        await finished(center, Traced())
        await page.goto(f"{center.base}/admin")
        await page.locator("#rows .link").click()
        await page.get_by_role("button", name="Make it a test").click()
        await expect(page.get_by_role("dialog", name="This call as a test")).to_contain_text(
            "which is no place for a customer's data. So it doesn't say who called")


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
        await expect(dialog.get_by_role("button", name="Make it a test")).to_have_count(0)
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
            assert await on_top(page.locator("#every-title"))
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
            assert await too_wide(page) + await broken_words(page) == [], width
            await page.locator("#rows .link").first.click()
            await expect(page.locator("#turns")).to_contain_text("Turn 1")
            assert await too_wide(page) + await broken_words(page) == [], f"the dialog at {width}"
            await page.keyboard.press("Escape")
