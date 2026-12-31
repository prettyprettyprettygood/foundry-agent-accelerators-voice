"""Several businesses in one deployment: what each has to itself, and what they share."""

from __future__ import annotations

import pytest
from conftest import ALLAN, KIM, SAM
from fastapi.testclient import TestClient
from running import running, signed_in_as
from stand_in import gate, mcp_client, token

import routes
from app import create_app
from config import CONTAINER_APPS, Config, ConfigError
from core import calls
from core.pack import load
from core.pack_check import OUR_PATHS
from core.records import Records
from core.store import MemoryStore
from guards import PHONE

SHOP, BANK = "retail-orders", "card-services"


async def wants_a_person(center, address: str = "198.51.100.7") -> tuple:
    """A caller who waits for one, and their ticket."""
    caller = await center.call(address=address)
    call = await caller.until("call")
    await caller.send("person")
    await caller.until("status", stage="waiting")
    queue = await center.ask(KIM, "GET", "/api/desk/queue")
    return caller, next(ticket for ticket in queue if ticket["call_id"] == call["id"])


async def test_every_business_has_its_own_customers_desk_and_settings():
    async with running(others=[BANK]) as shop:
        bank = shop.at(BANK)
        assert (shop.base, bank.base) == (f"{shop.origin}/{SHOP}", f"{shop.origin}/{BANK}")
        for center, company in ((shop, "Adventure Works"), (bank, "Woodgrove Bank")):
            assert company in await (await center.call(address=f"{company}'s")).hears()
        await shop.leave()
        _, ticket = await wants_a_person(bank)
        assert await shop.ask(KIM, "GET", "/api/desk/queue") == []
        assert (await shop.api(KIM, "GET", f"/api/desk/tickets/{ticket['id']}"))[0] == 404
        for center, live in ((shop, 0), (bank, 1)):
            assert len((await center.ask(SAM, "GET", "/api/supervisor/live"))["calls"]) == live
            assert len(await center.ask(SAM, "GET", "/api/supervisor/calls")) == live + 1
            found = await center.ask(ALLAN, "POST", "/api/customers/search", {"search": "Casey"})
            assert len(found["customers"]) == (center is shop)
        assert (await shop.api(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}"))[0] == 404

        await bank.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": False})
        for center, changes in ((shop, 0), (bank, 1)):
            now = await center.ask(SAM, "GET", "/api/supervisor/overview")
            assert (now["settings"]["ai_calls"], len(now["setting_changes"])) == (not changes, changes)


async def test_staff_only_hear_about_the_business_they_have_open():
    async with running(others=[BANK]) as shop:
        bank = shop.at(BANK)
        at_the_shop, at_the_bank = await shop.desk(KIM), await bank.desk(KIM)
        _, asked_first = await wants_a_person(bank)
        _, asked_later = await wants_a_person(shop, "198.51.100.8")
        for desk, ticket in ((at_the_bank, asked_first), (at_the_shop, asked_later)):
            assert (await desk.until("event", event__type="handoff"))["event"]["ticket"] == ticket["id"]


async def test_they_share_the_lines():
    async with running(others=[BANK], max_live_calls=1) as shop:
        first = await shop.call(address="198.51.100.1")
        await first.until("call")
        refused = await shop.at(BANK).call(address="198.51.100.2")
        assert "busy" in (await refused.until("ended"))["text"]
        board = await shop.at(BANK).ask(SAM, "GET", "/api/supervisor/live")
        assert (board["calls"], board["lines_taken"]) == ([], 1)
        await first.send("hang_up")
        await first.closed()
        await (await shop.at(BANK).call(address="198.51.100.2")).until("call")


async def test_they_share_the_new_calls_of_a_minute(monkeypatch):
    monkeypatch.setattr(calls, "NEW_CALLS_PER_MINUTE", 1)
    async with running(others=[BANK]) as shop:
        await (await shop.call(address="198.51.100.1")).until("call")
        refused = await shop.at(BANK).call(address="198.51.100.2")
        assert "busy" in (await refused.until("ended"))["text"]


async def test_nobody_talks_to_callers_of_two_businesses_at_once():
    async with running(others=[BANK]) as shop:
        bank = shop.at(BANK)
        (_, first), (_, second) = await wants_a_person(shop), await wants_a_person(bank, "198.51.100.8")
        await shop.ask(SAM, "POST", f"/api/desk/tickets/{first['id']}/claim")
        for path in (f"/desk/tickets/{second['id']}/claim", f"/supervisor/calls/{second['call_id']}/take-over"):
            status, answer = await bank.api(SAM, "POST", f"/api{path}")
            assert (status, answer["detail"]) == (
                409, "You're on a call at Adventure Works. Finish it or put it back first.")
        await shop.ask(SAM, "POST", f"/api/desk/tickets/{first['id']}/release")
        await bank.ask(SAM, "POST", f"/api/desk/tickets/{second['id']}/claim")


async def test_each_voice_agent_only_reaches_its_own_business():
    async with running(others=[BANK], gate=gate()) as shop:
        _, ref = shop.at(BANK).engine.calls.open("browser", "somebody")
        for name, answer in ((BANK, "waiting_for_keypad"), (SHOP, "refused")):
            async with mcp_client(shop.origin, token(), f"/mcp/{name}") as agent:
                tools = {tool.name for tool in (await agent.list_tools()).tools}
                assert ("search_policy" in tools) and answer in (await agent.call_tool("verify_caller", {
                    "call_ref": ref, "account_number": "WB-61204"})).content[0].text
        async with shop.http.post(f"{shop.origin}/mcp/{BANK}", json={}) as response:
            assert response.status == 401


@pytest.fixture
def both():
    app = create_app(Config(sign_in=CONTAINER_APPS, phone_number="+1 425 555 0100"), packs=[load(SHOP), load(BANK)])
    with TestClient(app, base_url="https://voice.example", follow_redirects=False) as client:
        yield client


def test_every_page_is_under_the_name_of_its_scenario(both):
    kim = signed_in_as(KIM)
    assert both.get("/readyz").json() == {"status": "ready", "backend": "simulator",
                                          "scenarios": {SHOP: f"/{SHOP}", BANK: f"/{BANK}"}}
    for name in (SHOP, BANK):
        assert both.get(f"/{name}?as=alex").headers["location"] == f"/{name}/?as=alex"
        assert both.get(f"/{name}/desk", headers=kim).status_code == 200
        assert both.get(f"/{name}/desk?ticket=T-1&as=alex").headers["location"] == (
            f"/.auth/login/aad?post_login_redirect_uri=/{name}/desk%3Fticket%3DT-1%26as%3Dalex")
    for path in ("/desk", "/api/desk", "/api/config", "/mcp", f"/{SHOP}x/desk", f"/{SHOP}/{BANK}/desk"):
        assert both.get(path, headers=kim).status_code == 404, path


def test_the_phone_belongs_to_the_first(both):
    for name, number in ((SHOP, "+1 425 555 0100"), (BANK, "")):
        assert both.get(f"/{name}/api/config", headers=signed_in_as(KIM)).json()["phone_number"] == number


def test_no_scenario_can_take_an_address_of_ours():
    routers = (routes.pages, routes.api, routes.sockets, routes.shared, create_app(Config()))
    ours = {route.path.split("/")[1] for router in routers for route in router.routes if hasattr(route, "path")}
    assert ours - {""} | {PHONE.strip("/")} == OUR_PATHS


def test_what_only_works_with_a_single_scenario_says_so():
    packs = [load(SHOP), load(BANK)]
    for config, records in ((Config(demo=False), Records(MemoryStore(), SHOP)), (Config(agent_name="mine"), None)):
        with pytest.raises(ConfigError, match="only one scenario"):
            create_app(config, records=records, packs=packs)
