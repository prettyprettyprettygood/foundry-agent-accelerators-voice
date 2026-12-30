"""The page that says what the assistant can do: it has to match what the API does, for every business."""

from __future__ import annotations

import pytest
from browsing import accessible, broken_words, follow, someone, too_wide
from conftest import ALLAN, KIM, PACKS, SAM
from playwright.async_api import expect
from running import running

from core.pack import load
from core.profile import DAYS, profile


def test_it_counts_a_week_and_who_made_the_changes(center):
    def cancels() -> None:
        caller = center.verified_call()
        caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215"))

    cancels()  # too long ago to count
    center.clock.tick(days=DAYS, hours=1)
    center.engine.demo.refresh(reset=True)
    cancels()
    unsure = center.browser_call()
    unsure.tool("verify_caller", account_number="AW-20981")
    unsure.tool("request_handoff", reason="caller_request", summary="Doesn't have the code.")
    helped = center.verified_call("AW-31556", "615839")
    ticket = helped.tool("request_handoff", reason="complaint", summary="The parcel is late.")["ticket"]
    center.desk.claim(ticket, KIM)
    center.desk.act(ticket, KIM, "change_address", "SO-48377", {"saved_address": "work"}, "Asked for it.")
    center.browser_call()  # only listens

    assert profile(center.engine)["traffic"] == {
        "calls": 4, "asked": 3, "verified": 2, "reasons": {"caller_request": 1, "complaint": 1},
        "done": {"cancel_order": {"assistant": 1}, "change_address": {"people": 1}}}


async def test_it_shows_at_once_what_a_supervisor_changes(browser):
    async with running() as center, someone(browser, SAM) as board:
        await board.goto(f"{center.base}/supervisor")
        page = await follow(board, board.get_by_role("link", name="Everything Ava can do"))
        stages = page.locator("#stages")
        await expect(stages).to_contain_text("Ava answersOn")
        address = page.locator("#changes .item", has_text="Change delivery address")
        await expect(address).to_contain_text("On its own")
        await expect(address).to_contain_text("On the phoneWith approval")
        await expect(page.locator("#intro")).to_contain_text("Nobody has called")
        policy = page.locator("#answers details", has_text="Returns and refunds")
        await policy.locator("summary").click()

        for change, texts in (
                ({"modes": {"change_address": "assist"}, "limits": {"cancel_amount": 275.5}},
                 ("Change delivery addressWith approval", "Largest order the assistant can cancel$275.50")),
                ({"ai_actions": False}, ("Change delivery addressPaused", "Start a returnPaused")),
                ({"ai_calls": False}, ("Ava answersOffNew calls go straight to people.",))):
            center.engine.settings.change("Sam", change)
            await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # somebody comes back to it
            for text in texts:
                await expect(stages).to_contain_text(text)
        await expect(address).not_to_contain_text("On the phone")  # that's no exception any more
        await expect(policy).to_have_attribute("open", "")
        await expect(page.get_by_role("link", name="Open the supervisor page")).to_have_attribute("href", board.url)


@pytest.mark.parametrize("pack", PACKS)
async def test_every_business_is_on_it_completely(browser, pack):
    meta = load(pack).meta
    async with running(scenario=pack) as center, someone(browser, ALLAN) as admin:
        await admin.goto(f"{center.base}/admin")
        page = await follow(admin, admin.get_by_role("link", name=f"Everything {meta['assistant']} can do"))
        main = page.get_by_role("main")
        for kind in ("actions", "queues", "reasons", "limits"):
            for spec in meta.get(kind, {}).values():
                await expect(main).to_contain_text(spec["label"])
        for spec in meta["actions"].values():
            action = page.locator("#changes .item", has_text=spec["description"])
            always = spec.get("mode") == "assist"
            await expect(action).to_contain_text("Always with approval" if always else "On its own")
        await expect(main).not_to_contain_text("Open the supervisor page")  # an admin can't
        await expect(main).not_to_contain_text("undefined")
        for title in await page.locator("#answers summary").all():
            await title.click()
        for scheme in ("light", "dark"):
            await page.emulate_media(color_scheme=scheme)
            await accessible(page)
        for width in (375, 760, 1000, 1240, 1440):
            await page.set_viewport_size({"width": width, "height": 900})
            assert await too_wide(page) + await broken_words(page) == [], width
