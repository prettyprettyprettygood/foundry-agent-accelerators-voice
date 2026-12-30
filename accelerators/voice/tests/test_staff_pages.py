"""The desk and the supervisor's page in a real browser, with callers on the line. axe-core checks them, too."""

from __future__ import annotations

import asyncio
import json
import re
import threading

import pytest
from browsing import SAMPLE, accessible, held, say, someone, take_call, too_wide, verify
from conftest import KIM, SAM
from playwright.async_api import expect
from running import eventually, running, signed_in_as
from stand_in import gate, voice_service

from core import switchboard
from core.decisions import Change
from core.people import User
from core.store import MemoryStore
from core.tools import Toolbox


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


async def test_days_and_times_are_the_ones_where_the_company_is(browser):
    """This associate's day starts almost 24 hours before the company's."""
    async with (running(scenario="insurance-claims") as center,
                someone(browser, KIM, timezone_id="Pacific/Kiritimati") as desk):
        at = {"inspection": "2026-06-18T15:30"}
        center.engine.records.apply("CI-30418", "CL-70231", "1", "Kim", "2026-06-15T12:00Z", lambda *_: Change(at))
        caller = await center.call()
        await caller.hears()
        await caller.verify("CI-30418", "274936")
        await caller.says("I'd like to speak to a person")
        await take_call(desk, center.base)
        await expect(desk.locator("#records details", has_text="CL-70231")).to_contain_text("Jun 18, 2026, 3:30 PM")
        await desk.locator("#records details", has_text="VH-5512").locator("summary").click()
        await desk.get_by_role("button", name="Open a claim").click()
        await expect(desk.get_by_label("Happened on")).to_have_attribute("max", str(center.engine.pack.today()))


async def test_the_desk_does_not_pretend_to_know_how_a_transfer_went(browser):
    async with running(phone=True, transfer_target="associates") as center, someone(browser, KIM) as desk:
        tools = Toolbox(center.engine)
        reference = tools.call("begin_call", {"call_ref": "none"})["call_ref"]
        about = {"call_ref": reference, "reason": "caller_request", "summary": "Help."}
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
            await take_call(kim, center.base)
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


async def test_the_desk_says_when_the_callers_connection_breaks(browser):
    async with running() as center, someone(browser, KIM) as desk:
        caller, talk = await center.call(), desk.locator("#conversation")
        await caller.until("call")
        await caller.send("person")
        await take_call(desk, center.base)
        center.cut("/ws/call")
        await expect(talk).to_contain_text("The caller's connection broke.")
        await say(desk, "Are you still there?")
        await desk.reload()
        await expect(talk).to_contain_text("The caller's connection broke.")
        await center.again(caller)
        await expect(talk).to_contain_text("The caller is connected again.")
        await caller.until("caption", speaker="associate", text="Are you still there?")


async def test_a_second_window_leaves_the_call_alone(browser, monkeypatch):
    """A page that isn't on a call connects again every 15 minutes, and here every half second."""
    monkeypatch.setattr(switchboard, "RENEW", 0.5)
    async with running() as center, someone(browser, KIM) as desk:
        caller, connections = await center.call(), []
        await caller.send("person")
        await take_call(desk, center.base)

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
        await take_call(desk, center.base)

        await desk.context.set_extra_http_headers({})
        await other.send("person")
        await expect(desk.locator("#expired")).to_be_visible()
        await accessible(desk)
        await desk.fill("#message", "I'm still here.")
        await desk.press("#message", "Enter")
        await caller.until("caption", speaker="associate", text="I'm still here.")
        async with desk.expect_popup() as popup:
            await desk.get_by_role("link", name="Sign in again").click()
        await expect(await popup.value).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=%2Fdesk$"))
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

        async with held(kim, "**/discard"):
            await kim.get_by_role("button", name="Discard").click()
            await kim.locator(".ticket").filter(has_not_text="boots").click()
            await expect(kim.locator("#caller")).to_contain_text("Morgan Lee")
            await kim.wait_for_timeout(400)  # until no other answer is on its way that would cover up a mistake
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
        await expect(sam.locator("#tiles")).to_have_attribute("aria-busy", "true")  # they're for another period
        async with sam.expect_response(lambda answer: answer.url.endswith("overview?hours=168") and answer.ok):
            await sam.clock.run_for(5000)
        await expect(sam.locator("#tiles")).to_have_attribute("aria-busy", "false")


async def test_a_limit_is_saved_the_way_it_was_typed(browser):
    """Also if the page loads fresh numbers in the meantime."""
    async with running() as center, someone(browser, SAM) as sam:
        await sam.goto(f"{center.base}/supervisor")
        limit = sam.locator("#limits input").first
        await expect(limit).not_to_have_value("")
        await limit.fill("")
        center.center.desk.change_settings(SAM, {"ai_actions": False})
        await expect(sam.get_by_label("Ava makes changes")).not_to_be_checked()
        await limit.press_sequentially("5")
        await limit.press("Enter")
        await expect(sam.locator("#log")).to_contain_text("$5")
        assert center.engine.settings.current()["limits"]["cancel_amount"] == 5
        await limit.fill("")
        await limit.blur()
        await expect(limit).to_have_value("5")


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


async def test_someone_without_a_role_is_told_what_to_do(browser):
    alex = User("alex", "Alex", frozenset())
    async with running() as center, someone(browser, alex, expected="status of 403") as page:
        await page.goto(f"{center.base}/desk")
        main = page.get_by_role("main")
        await expect(main).to_contain_text("you don't have a role that it needs")
        await expect(main.locator("dl")).to_contain_text(re.compile(r"Desk\s*Associate or Supervisor"))
        await accessible(page)


async def test_nothing_meant_for_one_caller_reaches_the_next(browser):
    async with running() as center, someone(browser, KIM) as desk:
        first, second = await center.call(), await center.call()
        await first.send("person")
        await take_call(desk, center.base)
        await first.send("text", text="My boots are too small")
        await expect(desk.locator("#conversation .unseen")).to_contain_text("My boots are too small")
        await desk.fill("#message", "I've refunded your")

        await second.send("person")
        await desk.locator(".ticket", has_not_text="On the line").click()
        await expect(desk.get_by_role("button", name="Take this call")).to_be_visible()
        await first.send("hang_up")
        await expect(desk.locator("#toasts")).to_contain_text("Your caller isn't on the line any more.")
        await desk.get_by_role("button", name="Take this call").click()
        await expect(desk.locator("#message")).to_be_visible()
        await expect(desk.locator("#message")).to_have_value("")
        await expect(desk.locator("#conversation .unseen")).not_to_contain_text("boots")


async def test_a_call_goes_on_while_its_details_are_missing(browser):
    async with running() as center, someone(browser, KIM, expected="404|503") as desk:
        caller = await center.call()
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        await desk.route("**/api/desk/tickets/*", lambda route: route.fulfill(status=503, body="Busy"), times=1)
        await desk.get_by_role("button", name="Take the next call").click()
        await expect(desk.locator("#message")).to_be_focused()
        await expect(desk.locator("#caller")).to_be_empty()
        await say(desk, "Hi, I'm Kim.")
        await caller.until("caption", speaker="associate", text="Hi, I'm Kim.")
        await expect(desk.locator("#caller")).to_contain_text("Unknown caller")

        await desk.goto(f"{center.base}/desk?ticket=T-00000")
        await expect(desk.locator("#toasts")).to_contain_text("That ticket is no longer open.")
        await expect(desk.locator("#caller")).to_contain_text("Unknown caller")
        await expect(desk.locator("#message")).to_be_visible()


async def test_an_associate_can_read_on_while_they_take_a_call(browser):
    async with running() as center, someone(browser, KIM) as desk:
        caller = await center.call()
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#caller")).to_contain_text("Unknown caller")
        await desk.evaluate("""() => {
            window.seen = [];
            new MutationObserver(() => seen.push(work.innerText)).observe(work, { childList: true, subtree: true });
          }""")
        async with held(desk, "**/api/desk/tickets/*"):
            await desk.get_by_role("button", name="Take this call").click()
            await expect(desk.locator("#message")).to_be_focused()
            await expect(desk.get_by_role("button", name="Finish")).to_be_visible()
        seen = await desk.evaluate("seen")
        assert seen and not [text for text in seen if "Unknown caller" not in text or "this page isn't" in text]


async def test_an_associate_who_opens_a_call_again_while_they_take_it_gets_the_whole_page(browser):
    async with running() as center, someone(browser, KIM) as desk:
        caller = await center.call()
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#caller")).to_contain_text("Unknown caller")
        async with held(desk, "**/api/desk/tickets/*"):
            async with held(desk, "**/api/desk/tickets/*/claim") as taken:
                await desk.get_by_role("button", name="Take this call").click()
                await taken.wait()
                await desk.locator(".ticket").click()
            await expect(desk.locator("#caller")).to_contain_text("Unknown caller")
            await expect(desk.get_by_role("button", name="Finish")).to_be_visible()
        await expect(desk.get_by_role("button", name="Finish")).to_be_visible()
        await say(desk, "Hi, I'm Kim.")
        await caller.until("caption", speaker="associate", text="Hi, I'm Kim.")


async def test_a_message_right_after_a_reconnect_waits_until_somebody_can_read_it(browser, monkeypatch):
    async with running() as center, someone(browser, KIM) as desk:
        caller, look_up, back = await center.call(), center.engine.handoffs.get, threading.Event()
        await caller.send("person")
        await take_call(desk, center.base)
        monkeypatch.setattr(center.engine.handoffs, "get", lambda ticket: back.wait(5) and look_up(ticket))
        for connection in list(center.server.server_state.connections):
            if connection.scope["path"] == "/ws/desk":
                connection.transport.abort()
        await expect(desk.locator("#offline")).to_be_visible()
        await expect(desk.locator("#offline")).to_be_hidden()
        await say(desk, "Are you still there?")
        await expect(desk.locator("#toasts")).to_contain_text("That wasn't sent")
        back.set()
        async with asyncio.timeout(5):
            while await desk.input_value("#message"):
                await desk.press("#message", "Enter")
        await caller.until("caption", speaker="associate", text="Are you still there?")


async def test_a_slow_answer_does_not_hide_a_caller(browser):
    async with running() as center, someone(browser, KIM) as desk, someone(browser, SAM) as sam:
        first, second = await center.call(), await center.call()
        await desk.goto(f"{center.base}/desk")
        await expect(desk.locator("#tickets")).to_contain_text("Nobody is waiting")
        async with held(desk, "**/api/desk/queue") as answer:
            await first.send("person")
            await answer.wait()
            await second.send("person")
            await expect(desk.locator(".ticket")).to_have_count(2)
        assert await desk.locator(".ticket").count() == 2

        await sam.goto(f"{center.base}/supervisor")
        lines = sam.locator("#live li.item")
        await expect(lines).to_have_count(2)
        async with held(sam, "**/api/supervisor/live") as answer:
            await answer.wait()
            third = await center.call(address="203.0.113.5")
            await expect(lines).to_have_count(3)
        assert await lines.count() == 3
        assert not third.connection.closed


async def test_a_change_that_comes_before_the_details_is_not_missed(browser):
    async with running() as center, someone(browser, KIM) as desk:
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await desk.goto(f"{center.base}/desk")
        async with held(desk, "**/api/desk/tickets/*") as details:
            await desk.locator(".ticket").click()
            await details.wait()
            await caller.send("hang_up")
            await expect(desk.locator("#count")).to_have_text("1 to call back")
        await expect(desk.locator("#conversation")).to_contain_text("The call has ended.")


async def test_enter_only_presses_the_button_that_was_chosen(browser):
    """After a request is gone, there's another button with the same name in its place."""
    async with running() as center, someone(browser, KIM) as desk:
        async def ask_for(address):
            change = {"action": "change_address", "record_id": "SO-48215", "details": {"saved_address": address}}
            await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/act", change)

        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await take_call(desk, center.base)
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        await ask_for("wrok")
        await ask_for("hmoe")
        requests = desk.locator("#prepared article")
        discard, hmoe = requests.get_by_role("button", name="Discard"), requests.filter(has_text="hmoe")
        await expect(discard).to_have_count(2)
        chosen = hmoe.get_by_role("button", name="Discard")
        await chosen.focus()
        await ask_for("cabni")
        await expect(discard).to_have_count(3)
        await expect(chosen).to_be_focused()
        await desk.keyboard.press("Enter")
        await expect(hmoe).to_contain_text("Discarded by Kim Akers")
        await expect(desk.locator("#details")).to_be_focused()
        await desk.keyboard.press("Enter")
        await desk.wait_for_timeout(300)
        assert await discard.count() == 2


async def test_a_note_outlives_the_sign_in(browser):
    async with running() as center, someone(browser, KIM, expected="401") as desk:
        await desk.context.route("**/.auth/**", lambda route: route.fulfill(body="Sign in"))
        caller, dialog = await center.call(), desk.get_by_role("dialog")
        await caller.send("person")
        await take_call(desk, center.base)
        await expect(desk.locator("#message")).to_be_focused()
        await caller.send("hang_up")
        await expect(desk.locator("#work")).to_be_focused()  # there's nobody left to write to

        await desk.get_by_role("button", name="Finish").click()
        await dialog.get_by_label("Note").fill("We talked about the boots.")
        await desk.context.set_extra_http_headers({})
        await dialog.get_by_role("button", name="Finish").click()
        await expect(dialog).to_contain_text("You need to sign in again. Open the sign-in page in a new tab, then try")
        await accessible(desk)
        async with desk.expect_popup() as popup:
            await dialog.get_by_role("link", name="Open the sign-in page").click()
        await expect(await popup.value).to_have_url(re.compile(r"/\.auth/login/aad\?post_login_redirect_uri=%2Fdesk"))
        await desk.context.set_extra_http_headers(signed_in_as(KIM))
        await dialog.get_by_role("button", name="Finish").click()
        await expect(dialog).to_have_count(0)
        [call] = center.engine.calls.since(1)
        assert call["handoff"]["note"] == "We talked about the boots."


async def test_an_associate_finishes_a_ticket_on_a_slow_connection(browser):
    """The page hears about it before the answer is there. That mustn't look as if a colleague had been faster."""
    async with running() as center, someone(browser, KIM) as desk:
        caller = await center.call()
        await caller.send("person")
        await take_call(desk, center.base)
        await desk.get_by_role("button", name="Finish").click()
        async with held(desk, "**/resolve") as finished:
            await desk.get_by_role("dialog").get_by_role("button", name="Finish").click()
            await finished.wait()
            await desk.wait_for_timeout(500)
            await expect(desk.locator("#toasts")).not_to_contain_text("no longer open")
        await expect(desk.get_by_role("dialog")).to_have_count(0)
        await expect(desk.locator("#work")).to_contain_text("Nobody needs you right now.")


async def test_a_dialog_can_be_closed_while_its_request_is_on_the_way(browser):
    async with running() as center, someone(browser, KIM, expected="503") as desk:
        caller, dialog = await center.call(), desk.get_by_role("dialog")
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await take_call(desk, center.base)
        helmet, change = desk.locator("#records details", has_text="SO-48215"), "Change delivery address"
        await helmet.locator("summary").click()
        for answer in ({"status": 503, "body": "Busy"}, {}):
            await helmet.get_by_role("button", name=change).click()
            await dialog.get_by_label("Saved address").fill("wrok")
            async with held(desk, "**/act", **answer):
                await dialog.get_by_role("button", name=change).click()
                await dialog.get_by_role("button", name="Close").click()
                await expect(dialog).to_have_count(0)
            if answer:
                await expect(desk.locator("#toasts")).to_contain_text("error 503")
        await expect(desk.locator("#prepared")).to_contain_text("isn't saved on the account")
        await expect(dialog).to_have_count(0)  # the approval that would come next can wait


async def test_everybody_sees_who_said_what(browser):
    async with (running() as center, someone(browser) as caller, someone(browser, KIM) as kim,
                someone(browser, SAM) as sam):
        await caller.goto(center.base)
        await caller.get_by_role("button", name="Start call").click()
        await caller.get_by_role("button", name="Talk to a person").click()
        await take_call(kim, center.base)
        await say(kim, "My colleague knows more about this.")
        await caller.get_by_role("button", name="Turn on microphone").click()
        await expect(caller.locator("#microphone")).to_have_text("Mute")
        await kim.get_by_role("button", name="Put back").click()
        await expect(caller.locator("#state")).to_have_text("An associate is on the way")
        await expect(caller.locator("#microphone")).to_be_visible()  # it's still on
        await take_call(sam, center.base)
        await say(sam, "Hi, I'm Sam.")
        for page, names in ((caller, ["Kim Akers", "Sam Centrell"]), (sam, ["Kim Akers", "You"])):
            await expect(page.locator(".line[data-speaker=associate] .who")).to_have_text(names)
        await expect(sam.locator(".line[data-mine]")).to_have_count(1)


async def test_the_bell_rings_as_soon_as_the_associate_is_free(browser):
    count = """window.rings = 0;
        const start = OscillatorNode.prototype.start;
        OscillatorNode.prototype.start = function (...at) { window.rings += 0.5; return start.apply(this, at); };"""
    async with running() as center, someone(browser, KIM, script=count) as desk:
        callers = []

        async def another(address: str) -> None:
            callers.append(await center.call(address=address))
            await callers[-1].send("person")
            await expect(desk.locator(".ticket")).to_have_count(len(callers))

        await desk.goto(f"{center.base}/desk")
        await desk.get_by_role("button", name="Ring for new calls").click()
        assert await desk.evaluate("rings") == 1
        await another("203.0.113.5")
        assert await desk.evaluate("rings") == 2
        await desk.get_by_role("button", name="Take the next call").click()
        await expect(desk.locator("#message")).to_be_visible()
        await another("203.0.113.6")
        assert await desk.evaluate("rings") == 2, "nobody wants to hear that in the middle of a call"
        await callers[0].send("hang_up")
        await expect(desk.locator("#message")).to_be_hidden()
        await another("203.0.113.7")
        assert await desk.evaluate("rings") == 3


async def test_the_focus_never_jumps_to_another_button_with_the_same_name(browser):
    """Such buttons have a key. Should somebody forget one, the panel gets the focus, and Enter presses nothing."""
    async with running() as center, someone(browser, KIM) as desk:
        await desk.goto(f"{center.base}/desk")
        assert await desk.evaluate("""async () => {
            const { button, h, show } = await import("/static/dom.js"), panel = h("div", { tabindex: "-1" });
            const list = (...names) => show(panel, names, () => names.map(() => button("Discard", () => {})));
            document.body.append(panel);
            list("first", "second");
            panel.lastChild.focus();
            list("second");
            const alone = document.activeElement === panel.lastChild;
            list("second", "third");
            return [alone, document.activeElement === panel];
          }""") == [True, True]


async def test_a_filter_does_not_hide_that_somebody_waits(browser):
    async with running() as center, someone(browser, KIM) as desk:
        await desk.goto(f"{center.base}/desk")
        await desk.locator("#filter").select_option(label="Returns")
        caller = await center.call()
        await caller.send("person")
        await expect(desk.locator("#tickets")).to_contain_text("1 caller is waiting in another queue.")
        await accessible(desk)
        await desk.get_by_role("button", name="Show all queues").click()
        await desk.get_by_role("button", name="Take the next call").click()
        await expect(desk.locator("#message")).to_be_visible()


async def test_the_desk_works_while_the_records_are_out_of_reach(browser, monkeypatch):
    async with running(scenario="it-service-desk") as center, someone(browser, KIM) as desk:
        def away(*_):
            raise ConnectionError("Your own system doesn't answer.")

        caller, about = await center.call(), desk.locator("#details")
        await caller.hears()
        account = center.engine.pack.seed()[0][0]
        await caller.verify(account["id"], account["code"])
        await caller.says("My laptop screen is broken and I can't work")
        await caller.send("person")
        with monkeypatch.context() as patch:
            patch.setattr(center.engine.records, "all", away)
            await take_call(desk, center.base)
            await expect(about).to_contain_text("They can't be loaded right now.")
            await expect(desk.locator("#caller")).to_contain_text("Verified caller")
            await expect(desk.locator("#prepared")).to_contain_text("an AI model, filled in what the caller wants")
            await expect(desk.locator("#prepared")).to_contain_text("Problem: My laptop screen is broken")
        await expect(about.locator("#records details").first).to_be_visible()
        await expect(desk.locator("#caller")).to_contain_text(account["name"])


async def test_an_associate_sees_what_else_the_customer_called_about(browser):
    async with running() as center, someone(browser, KIM) as desk:
        for _ in range(2):  # the first time, they hang up while they're waiting
            caller = await center.call()
            await caller.hears()
            await caller.says("I want to return the boots from order SO-46002, they are too small")
            await caller.verify()
            await caller.send("person")
            await caller.until("status", stage="waiting")
            if not center.center.desk.queue()[1:]:
                await caller.send("hang_up")
                await caller.closed()
        now, before = center.center.desk.queue()
        others = desk.locator("#others details")
        await desk.goto(f"{center.base}/desk?ticket={now['id']}")
        await expect(others).to_contain_text("To be called back")
        await expect(others).to_contain_text("Start a return, SO-46002")
        await accessible(desk)
        await others.get_by_role("button", name="Open this ticket").click()
        await expect(desk).to_have_url(re.compile(before["id"]))
        await expect(others).to_have_count(0)  # the other one isn't over yet

        await desk.locator(".ticket", has_text="Caller asked").first.click()
        await expect(others).to_contain_text("To be called back")
        center.center.desk.claim(before["id"], SAM)  # and the page hears about it
        center.center.desk.resolve(before["id"], SAM, "called_back", "Sends us photos of the soles.")
        await expect(others).to_contain_text("Called back, Sam Centrell")
        await expect(others).to_contain_text("Sends us photos of the soles.")


async def test_a_very_long_word_moves_nothing_out_of_sight(browser):
    """A link has no space to wrap at. It's in the summary of the call, and in the note of the request."""
    look, link = {"viewport": {"width": 1280, "height": 720}}, "https://help.example/" + "W" * 80
    async with (running(scenario="it-service-desk") as center, someone(browser, KIM, **look) as desk,
                someone(browser, SAM, **look) as supervisor):
        caller, account = await center.call(), center.engine.pack.seed()[0][0]
        await caller.hears()
        await caller.verify(account["id"], account["code"])
        await caller.says(f"My laptop screen is broken and I can't work, see {link}")
        await caller.says(f"I'd like to speak to a person, see {link}")
        await desk.goto(f"{center.base}/desk")
        await desk.locator(".ticket").click()
        await expect(desk.locator("#caller")).to_contain_text(link)
        await expect(desk.locator("#prepared")).to_contain_text(link)
        assert await too_wide(desk) == []
        await supervisor.goto(f"{center.base}/supervisor")
        await supervisor.get_by_role("button", name="Read along").click()
        await expect(supervisor.locator("#asked")).to_contain_text(link)
        assert await too_wide(supervisor) == []
