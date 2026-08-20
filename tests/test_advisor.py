"""Permit advisor: keyword matching against the real fixture, backend mocked."""

from __future__ import annotations

import pytest

from permitpulse.advisor import (
    CHICAGO_DOB_FACTS,
    ask_advisor,
    check_address_scope,
    find_permits_near_address,
    find_similar_permits,
)
from permitpulse.ai_backend import AIBackend
from permitpulse.cities import CHICAGO, CITIES, GREENWOOD_IN, NYC, NYC_DOB_FACTS, CityConfig
from permitpulse.sources import FixtureSource, PermitRecord, Snapshot


def _snapshot(records: list[PermitRecord]) -> Snapshot:
    return Snapshot(
        records=records,
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-08-18"),
        source="fixture_sample",
        note="test snapshot",
    )


def _record(**overrides) -> PermitRecord:
    base = dict(
        record_id="N1",
        permit_number="B1",
        permit_status="ACTIVE",
        permit_type="PERMIT - NEW CONSTRUCTION",
        issue_date="2026-06-15",
        application_start_date="2026-05-01",
        processing_time_days=10.0,
        work_type="New Construction",
        work_description="ERECT A NEW DECK IN THE BACKYARD",
        reported_cost=8000.0,
        community_area_code="71",
        ward="17",
        latitude=41.7,
        longitude=-87.6,
        address="1 MAIN ST",
    )
    base.update(overrides)
    return PermitRecord(**base)


class _FakeBackend(AIBackend):
    def __init__(self, response: str = "fake answer", model: str = "gemma4:e2b-mlx"):
        self.model = model
        self.response = response
        self.calls: list[tuple[str, str]] = []

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        return self.response


# -- find_similar_permits, against the real fixture --------------------------


def test_find_similar_permits_matches_on_work_type_keywords():
    snapshot = FixtureSource().fetch()
    matches = find_similar_permits(snapshot, "electrical work for my house")
    assert matches
    assert any("electrical" in (m.work_type or "").lower() for m in matches)


def test_find_similar_permits_respects_the_limit():
    snapshot = FixtureSource().fetch()
    matches = find_similar_permits(snapshot, "electrical work new construction alter", limit=2)
    assert len(matches) <= 2


def test_find_similar_permits_returns_nothing_for_an_empty_query():
    snapshot = FixtureSource().fetch()
    assert find_similar_permits(snapshot, "") == []


def test_find_similar_permits_returns_nothing_when_no_words_overlap():
    snapshot = _snapshot([_record(work_type="Electrical Work", work_description="rewire panel")])
    assert find_similar_permits(snapshot, "zzz nonword qqq") == []


def test_find_similar_permits_ranks_by_overlap_count():
    low = _record(record_id="LOW", work_description="deck")
    high = _record(record_id="HIGH", work_description="deck backyard porch addition deck")
    snapshot = _snapshot([low, high])
    matches = find_similar_permits(snapshot, "deck backyard porch addition")
    assert matches[0].record_id == "HIGH"


# -- check_address_scope -------------------------------------------------------


def test_check_address_scope_passes_a_chicago_zip():
    assert check_address_scope("permit question about 60602 downtown", CHICAGO) is None


def test_check_address_scope_flags_a_zip_that_matches_no_registered_city():
    warning = check_address_scope("my house is 1388 hove drive greenwood in 46143", CHICAGO)
    assert warning is not None
    assert "46143" in warning
    assert "Chicago" in warning


def test_check_address_scope_returns_none_when_no_zip_present():
    assert check_address_scope("I want to build a deck in my backyard", CHICAGO) is None


def test_check_address_scope_names_the_other_city_when_the_zip_belongs_to_it():
    warning = check_address_scope("I want to renovate my apartment, my zip is 10019", CHICAGO)
    assert warning is not None
    assert "10019" in warning
    assert "New York City" in warning


def test_check_address_scope_passes_an_nyc_zip_when_nyc_is_active():
    assert check_address_scope("my zip is 10019", NYC) is None


def test_check_address_scope_flags_a_chicago_zip_when_nyc_is_active():
    warning = check_address_scope("my zip is 60602", NYC)
    assert warning is not None
    assert "Chicago" in warning


# -- find_permits_near_address, against the real fixture -----------------------


def test_find_permits_near_address_matches_a_real_street():
    snapshot = FixtureSource().fetch()
    matches = find_permits_near_address(snapshot, "what permits are near 6637 S Greenwood Ave?")
    assert matches
    assert all("GREENWOOD" in (m.address or "") for m in matches)


def test_find_permits_near_address_returns_nothing_for_a_made_up_street():
    snapshot = FixtureSource().fetch()
    assert find_permits_near_address(snapshot, "anything at 123 Made Up Fake St") == []


def test_find_permits_near_address_returns_nothing_when_no_street_number():
    snapshot = FixtureSource().fetch()
    assert find_permits_near_address(snapshot, "I want to build a deck in my backyard") == []


# -- ask_advisor, backend mocked ----------------------------------------------


def test_ask_advisor_returns_answer_matches_and_model():
    snapshot = _snapshot([_record()])
    backend = _FakeBackend(response="Here's what the data shows.")
    result = ask_advisor(snapshot, "I want to build a deck in my backyard", backend)

    assert result["answer"] == "Here's what the data shows."
    assert result["model"] == "gemma4:e2b-mlx"
    assert len(result["matched_permits"]) == 1
    assert result["matched_permits"][0]["record_id"] == "N1"


def test_ask_advisor_grounds_the_system_prompt_in_facts_and_matches():
    snapshot = _snapshot([_record()])
    backend = _FakeBackend()
    ask_advisor(snapshot, "I want to build a deck in my backyard", backend)

    system_prompt, user_prompt = backend.calls[0]
    assert user_prompt == "I want to build a deck in my backyard"
    assert CHICAGO_DOB_FACTS in system_prompt
    assert "312.744.3449" in system_prompt
    assert "ERECT A NEW DECK IN THE BACKYARD" in system_prompt
    assert "answer ONLY" in system_prompt.lower() or "answer only" in system_prompt.lower()


def test_ask_advisor_tells_the_model_when_there_are_no_matches():
    snapshot = _snapshot([_record(work_description="rewire electrical panel", work_type="Electrical Work")])
    backend = _FakeBackend()
    ask_advisor(snapshot, "zzz nonword qqq unrelated", backend)

    system_prompt, _ = backend.calls[0]
    assert "No matching permit records" in system_prompt


def test_ask_advisor_prepends_the_scope_warning_when_address_is_out_of_scope():
    snapshot = _snapshot([_record()])
    backend = _FakeBackend(response="general Chicago info")
    result = ask_advisor(
        snapshot, "deck project at 1388 hove drive greenwood in 46143", backend
    )

    assert result["answer"].startswith("The address you mentioned (zip 46143)")
    assert "general Chicago info" in result["answer"]
    system_prompt, _ = backend.calls[0]
    assert "OUT OF SCOPE" in system_prompt


def test_ask_advisor_does_not_prepend_a_warning_for_a_chicago_question():
    snapshot = _snapshot([_record()])
    backend = _FakeBackend(response="general Chicago info")
    result = ask_advisor(snapshot, "deck project at 60602", backend)

    assert result["answer"] == "general Chicago info"


def test_ask_advisor_prefers_address_specific_matches_over_keyword_matches():
    named_street = _record(record_id="STREET", address="6637 S GREENWOOD AVE", work_description="rewire panel")
    other = _record(record_id="OTHER", address="1 MAIN ST")
    snapshot = _snapshot([named_street, other])
    backend = _FakeBackend()
    result = ask_advisor(snapshot, "what's needed at 6637 S Greenwood Ave", backend)

    assert [m["record_id"] for m in result["matched_permits"]] == ["STREET"]
    system_prompt, _ = backend.calls[0]
    assert "ADDRESS-SPECIFIC" in system_prompt


# -- ask_advisor, NYC snapshot: no cost field, NYC facts -----------------------


def _nyc_snapshot(records: list[PermitRecord]) -> Snapshot:
    return Snapshot(
        records=records,
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-08-18"),
        source="fixture_sample",
        note="test nyc snapshot",
        city_id="nyc",
    )


def _nyc_record(**overrides) -> PermitRecord:
    base = dict(
        record_id="NYC1",
        permit_number="J1",
        permit_status="ISSUED",
        permit_type="NB",
        issue_date="2026-06-15",
        application_start_date="2026-05-01",
        processing_time_days=45.0,
        work_type="OT",
        work_description="job type A2, work type OT",
        reported_cost=None,
        community_area_code="Midtown-Times Square",
        ward=None,
        latitude=40.75,
        longitude=-73.98,
        address="200 W 44 STREET",
        city_id="nyc",
    )
    base.update(overrides)
    return PermitRecord(**base)


def test_ask_advisor_uses_the_snapshots_own_city_facts_and_resources():
    snapshot = _nyc_snapshot([_nyc_record()])
    backend = _FakeBackend()
    result = ask_advisor(snapshot, "I want to renovate my apartment, my zip is 10019", backend)

    assert result["city"] == "nyc"
    system_prompt, _ = backend.calls[0]
    assert NYC_DOB_FACTS in system_prompt
    assert "(212) 566-5000" in system_prompt
    assert CHICAGO_DOB_FACTS not in system_prompt
    assert "New York City" in system_prompt
    # in-scope zip -> no out-of-scope warning prepended
    assert not result["answer"].startswith("The address you mentioned")


# NYC now has real cost data (has_cost_field=True), so the "no cost field" case
# is no longer NYC's -- this exercises the still-generic, reusable
# has_cost_field=False path with a synthetic city, for whichever future city
# needs it.
_NO_COST_CITY = CityConfig(
    city_id="testcity",
    display_name="Test City",
    socrata_domain="example.test",
    dataset_id="abcd-1234",
    zip_prefixes=("99999",),
    has_cost_field=False,
    cost_field=None,
    area_field="area",
    area_lookup=None,
    facts="Test City facts.",
    official_resources=[],
)


def test_ask_advisor_never_shows_cost_for_a_city_with_no_cost_field(monkeypatch):
    monkeypatch.setitem(CITIES, "testcity", _NO_COST_CITY)
    snapshot = Snapshot(
        records=[_record(city_id="testcity")],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-08-18"),
        source="fixture_sample",
        city_id="testcity",
    )
    backend = _FakeBackend()
    ask_advisor(snapshot, "renovating my kitchen", backend)

    system_prompt, _ = backend.calls[0]
    assert "reported cost" not in system_prompt.lower()
    assert "no cost data" in system_prompt.lower()


def test_ask_advisor_flags_a_chicago_zip_when_nyc_snapshot_is_loaded():
    snapshot = _nyc_snapshot([_nyc_record()])
    backend = _FakeBackend(response="general NYC info")
    result = ask_advisor(snapshot, "renovation project at 60602", backend)

    assert result["answer"].startswith("The address you mentioned (zip 60602)")
    assert "Chicago" in result["answer"]


# -- ask_advisor, facts-only city with no dataset (Greenwood, IN) --------------


def test_ask_advisor_works_with_no_snapshot_for_a_facts_only_city():
    backend = _FakeBackend(response="You'll need a permit for that shed.")
    result = ask_advisor(None, "I want to build a shed, my zip is 46142", backend, city=GREENWOOD_IN)

    assert result["city"] == "greenwood_in"
    assert result["matched_permits"] == []
    assert result["answer"] == "You'll need a permit for that shed."


def test_ask_advisor_skips_permit_matching_for_a_facts_only_city(monkeypatch):
    import permitpulse.advisor as advisor_mod

    called = {"near": False, "similar": False}
    monkeypatch.setattr(
        advisor_mod, "find_permits_near_address", lambda *a, **k: called.__setitem__("near", True)
    )
    monkeypatch.setattr(
        advisor_mod, "find_similar_permits", lambda *a, **k: called.__setitem__("similar", True)
    )
    backend = _FakeBackend()
    ask_advisor(None, "I want to build a shed", backend, city=GREENWOOD_IN)

    assert called == {"near": False, "similar": False}


def test_ask_advisor_tells_the_model_theres_no_permit_database_for_greenwood():
    backend = _FakeBackend()
    ask_advisor(None, "I want to build a shed", backend, city=GREENWOOD_IN)

    system_prompt, _ = backend.calls[0]
    assert "NO PERMIT DATABASE" in system_prompt
    assert "never invent" in system_prompt.lower()
    assert "Kenneth Seal" in system_prompt
    assert "shed or barn" in system_prompt.lower()


def test_ask_advisor_raises_without_a_snapshot_or_explicit_city():
    backend = _FakeBackend()
    with pytest.raises(ValueError):
        ask_advisor(None, "hello", backend)
