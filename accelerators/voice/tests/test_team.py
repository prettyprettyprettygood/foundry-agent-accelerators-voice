"""Test users: who may work as one, what that allows, and what the audit trail says."""

from __future__ import annotations

import pytest
from conftest import ALLAN, KIM
from fastapi.testclient import TestClient
from running import running, signed_in_as

from app import create_app
from config import AUTHENTICATED, CONTAINER_APPS, OFF, PUBLIC, Config
from core.pack import PackError
from core.people import ADMIN, SUPERVISOR, TESTER, User
from core.team import load_team

DEBRA = User("debra", "Debra Berger", frozenset({TESTER}))
PAT = User("pat", "Pat Doe", frozenset())
FROM_OUR_PAGE = {"origin": "https://voice.example", "x-voice-page": "1"}


@pytest.fixture
def site():
    def build(**settings) -> TestClient:
        return TestClient(create_app(Config(sign_in=CONTAINER_APPS, **settings)), base_url="https://voice.example",
                          headers=FROM_OUR_PAGE, follow_redirects=False)
    return build


@pytest.mark.parametrize(("member", "opens"), [
    ("alex", {"/desk"}), ("miriam", {"/desk", "/supervisor", "/admin", "/assistant"}),
    ("irvin", {"/admin", "/customers", "/assistant"}), ("patti", set())])
def test_a_tester_sees_what_the_test_user_sees_and_no_more(site, member, opens):
    everything = User("debra", "Debra Berger", frozenset({TESTER, SUPERVISOR, ADMIN}))
    with site() as client:
        for path in ("/desk", "/supervisor", "/admin", "/customers", "/assistant"):
            for person in (DEBRA, everything):
                for place in (path, f"/api{path}"):
                    status = client.get(f"{place}?as={member}", headers=signed_in_as(person)).status_code
                    assert status == (200 if path in opens else 403), (place, person)


@pytest.mark.parametrize(("person", "demo", "member"), [
    (KIM, True, "alex"), (KIM, True, "miriam"), (DEBRA, False, "alex"), (DEBRA, True, "nobody"), (None, True, "alex")])
def test_a_name_in_the_address_does_nothing_for_anybody_else(site, person, demo, member):
    with site(demo=demo) as client:
        for path in ("/api/desk", "/api/supervisor", "/api/customers"):
            with_name, without = (client.get(address, headers=signed_in_as(person))
                                  for address in (f"{path}?as={member}", path))
            assert (with_name.status_code, with_name.json()) == (without.status_code, without.json())


async def test_the_audit_trail_names_the_person_behind_a_test_user():
    async with running() as center:
        caller = await center.call(user=DEBRA)
        call = await caller.until("call")
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket, = await center.ask(DEBRA, "GET", "/api/desk/queue?as=alex")
        await center.ask(DEBRA, "POST", f"/api/desk/tickets/{ticket['id']}/claim?as=alex")
        desk = await center.opened("desk?as=alex", center.headers(DEBRA))
        await desk.send_json({"type": "join", "ticket": ticket["id"]})
        await caller.until("status", on_the_line=True, associate="Alex Wilber")

        other = User("lee", "Lee Gu", frozenset({TESTER}))  # who works as Alex too, in another room
        status, answer = await center.api(other, "POST", f"/api/desk/tickets/{ticket['id']}/resolve?as=alex",
                                          {"resolution": "completed"})
        assert status == 409, answer
        await center.ask(DEBRA, "POST", f"/api/desk/tickets/{ticket['id']}/resolve?as=alex",
                         {"resolution": "completed"})
        await center.ask(DEBRA, "PATCH", "/api/supervisor/settings?as=miriam", {"ai_calls": False})

        trail = center.engine.calls.audit(call["id"])
        assert {line["actor"] for line in trail if "Alex" in line["actor"]} == {
            "associate:Alex Wilber, tested by Debra Berger"}
        overview = await center.ask(DEBRA, "GET", "/api/supervisor/overview?as=miriam")
        assert overview["setting_changes"][0]["actor"] == "supervisor:Miriam Graham, tested by Debra Berger"


async def test_calls_count_for_the_person_and_not_for_the_test_user():
    async with running(caller_access=AUTHENTICATED) as center:
        for member in ("alex", "miriam"):
            page = await center.opened(f"call?as={member}", center.headers(DEBRA))
            assert (await page.receive_json())["type"] != "ended"
        third = await center.opened("call?as=irvin", center.headers(DEBRA))
        assert "busy" in (await third.receive_json())["text"]


# ---- the start page --------------------------------------------------------------------------------------------------

def test_the_start_page_offers_test_users_only_to_testers(site):
    def start(client: TestClient, person: User | None) -> dict:
        return client.get("/api/start", headers=signed_in_as(person)).json()

    with site() as client:
        mine = start(client, DEBRA)
        assert mine["user"]["name"] == "Debra Berger" and mine["signs_in"] and mine["takes_calls"]
        assert [(m["id"], m["roles"]) for m in mine["team"]] == [
            ("alex", ["Associate"]), ("miriam", ["Supervisor"]), ("irvin", ["Admin"]), ("patti", [])]
        assert mine["scenarios"][0].keys() == {"path", "company", "industry", "title", "summary", "assistant"}
        assert start(client, ALLAN)["team"] == start(client, PAT)["team"] == []
    with site(demo=False) as client:
        assert start(client, DEBRA)["team"] == []


@pytest.mark.parametrize(("access", "page", "answer"), [
    (AUTHENTICATED, 302, 401), (OFF, 302, 401), (PUBLIC, 200, 200)])
def test_the_start_page_needs_a_sign_in_unless_anybody_may_call(site, access, page, answer):
    with site(caller_access=access) as client:
        assert (client.get("/start").status_code, client.get("/api/start").status_code) == (page, answer)
        assert client.get("/start", headers=signed_in_as(PAT)).status_code == 200


def test_a_caller_hears_as_whom_they_can_answer_their_own_call(site):
    with site() as client:
        for person, member, expected in ((DEBRA, "", "alex"), (DEBRA, "?as=patti", "alex"), (DEBRA, "?as=miriam", ""),
                                         (KIM, "", ""), (PAT, "", None), (ALLAN, "", None)):
            setup = client.get(f"/api/config{member}", headers=signed_in_as(person)).json()
            assert setup["demo"]["desk_as"] == expected, (person, member)


# ---- scenarios/team.py -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("team", "problem"), [
    ('[Member("Alex", "Alex Wilber", ("Associate",), "")]', "the id 'Alex' must be unique, in lowercase"),
    ('[Member("alex", "Alex Wilber", (), ""), Member("alex", "Alex Two", (), "")]', "Alex Two: the id 'alex' must be"),
    ('[Member("alex", "Alex Wilber", ("Tester",), "")]', "Alex Wilber: Tester isn't a role"),
    ('{"alex": "Alex Wilber"}', "TEAM must be a list")])
def test_a_mistake_in_the_team_is_found_at_the_start(tmp_path, team, problem):
    (tmp_path / "team.py").write_text(f"from core.team import Member\n\nTEAM = {team}\n")
    with pytest.raises(PackError, match=problem):
        load_team(tmp_path)


def test_without_a_team_there_are_no_test_users(tmp_path):
    assert load_team(tmp_path) == {}
