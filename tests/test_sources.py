"""Parsing and snapshot plumbing -- no network."""

from __future__ import annotations

import json

import pytest
import requests

from permitpulse.cities import CHICAGO, NYC, match_city_by_zip
from permitpulse.sources import (
    CHICAGO_COMMUNITY_AREAS,
    FIXTURE_PATH,
    FixtureSource,
    PermitDataError,
    PermitRecord,
    Snapshot,
    SocrataSource,
    _area_display_name,
    _as_float,
    _display_address,
    _to_record,
    _to_record_nyc,
    community_area_name,
    default_city_id,
    get_source,
    load_snapshot,
    save_snapshot,
    snapshot_path,
)

# -- Chicago community area lookup ------------------------------------------


def test_community_areas_has_all_77_standard_codes():
    assert len(CHICAGO_COMMUNITY_AREAS) == 77
    assert set(CHICAGO_COMMUNITY_AREAS) == {str(i) for i in range(1, 78)}


@pytest.mark.parametrize(
    "code,name",
    [
        ("1", "Rogers Park"),
        ("8", "Near North Side"),
        ("32", "Loop"),
        ("71", "Auburn Gresham"),
        ("25", "Austin"),
    ],
)
def test_community_area_name_matches_known_codes(code, name):
    assert CHICAGO_COMMUNITY_AREAS[code] == name
    assert community_area_name(code) == name


def test_community_area_name_handles_missing_or_unknown_codes():
    assert community_area_name(None) == "Unknown"
    assert community_area_name("") == "Unknown"
    assert community_area_name("999") == "Unknown (999)"


# -- Socrata row parsing -----------------------------------------------------


def test_as_float_coerces_socrata_string_numbers():
    assert _as_float("1500") == 1500.0
    assert _as_float("1500.5") == 1500.5
    assert _as_float(None) is None
    assert _as_float("") is None
    assert _as_float("not-a-number") is None


def test_display_address_combines_street_parts():
    row = {"street_number": "5435", "street_direction": "W", "street_name": "MADISON ST"}
    assert _display_address(row) == "5435 W MADISON ST"


def test_display_address_is_none_when_all_parts_are_missing():
    assert _display_address({}) is None


SOCRATA_ROW = {
    "id": "N2964307",
    "permit_": "B200507824",
    "permit_status": "ACTIVE",
    "permit_type": "PERMIT – EXPRESS PERMIT PROGRAM",
    "application_start_date": "2026-08-15T00:00:00.000",
    "issue_date": "2026-08-18T00:00:00.000",
    "processing_time": "3",
    "street_number": "8531",
    "street_direction": "S",
    "street_name": "SANGAMON ST",
    "work_type": "Electrical Work",
    "work_description": "LINE VOLTAGE ELECTRICAL WORK.",
    "reported_cost": "1500",
    "community_area": "71",
    "ward": "17",
    "latitude": "41.73872078695798",
    "longitude": "-87.64719343777521",
}


def test_to_record_maps_a_socrata_row():
    record = _to_record(SOCRATA_ROW)
    assert record is not None
    assert record.record_id == "N2964307"
    assert record.permit_number == "B200507824"
    assert record.permit_status == "ACTIVE"
    assert record.issue_date == "2026-08-18"
    assert record.application_start_date == "2026-08-15"
    assert record.processing_time_days == 3.0
    assert record.reported_cost == 1500.0
    assert record.community_area_code == "71"
    assert record.community_area_name == "Auburn Gresham"
    assert record.address == "8531 S SANGAMON ST"
    assert record.latitude == pytest.approx(41.73872078695798)
    assert record.longitude == pytest.approx(-87.64719343777521)


def test_to_record_rejects_rows_without_an_id_or_issue_date():
    assert _to_record({"permit_": "X"}) is None
    assert _to_record({"id": "X"}) is None


def test_to_record_tolerates_missing_optional_fields():
    thin = {"id": "N1", "issue_date": "2026-08-18T00:00:00.000"}
    record = _to_record(thin)
    assert record is not None
    assert record.reported_cost is None
    assert record.community_area_code is None
    assert record.community_area_name == "Unknown"
    assert record.address is None


# -- SocrataSource: URL/param building, HTTP mocked --------------------------


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else []

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


def test_fetch_page_sends_expected_params_and_headers():
    captured = {}

    class _S:
        def get(self, url, params=None, headers=None, timeout=None):
            captured.update(url=url, params=params, headers=headers)
            return _Resp(body=[SOCRATA_ROW])

    source = SocrataSource(app_token="tok123", session=_S())
    rows = source._fetch_page("issue_date > '2026-01-01'", 100, 0)
    assert rows == [SOCRATA_ROW]
    assert captured["url"] == "https://data.cityofchicago.org/resource/ydr8-5enu.json"
    assert captured["params"]["$limit"] == 100
    assert captured["params"]["$offset"] == 0
    assert captured["params"]["$order"] == "issue_date DESC"
    assert captured["params"]["$where"] == "issue_date > '2026-01-01'"
    assert captured["headers"]["X-App-Token"] == "tok123"


def test_fetch_page_omits_app_token_header_when_unset(monkeypatch):
    monkeypatch.delenv("SOCRATA_APP_TOKEN", raising=False)
    captured = {}

    class _S:
        def get(self, url, params=None, headers=None, timeout=None):
            captured.update(headers=headers)
            return _Resp(body=[])

    SocrataSource(session=_S())._fetch_page("q", 10, 0)
    assert "X-App-Token" not in captured["headers"]


def test_fetch_page_surfaces_rate_limit_clearly():
    source = SocrataSource(session=type("S", (), {"get": lambda self, *a, **k: _Resp(429)})())
    with pytest.raises(PermitDataError, match="rate-limited"):
        source._fetch_page("q", 10, 0)


def test_fetch_page_rejects_a_non_list_response():
    resp = _Resp(body={"error": "bad request"})
    source = SocrataSource(session=type("S", (), {"get": lambda self, *a, **k: resp})())
    with pytest.raises(PermitDataError, match="unexpected response shape"):
        source._fetch_page("q", 10, 0)


def test_fetch_rejects_nonsense_bounds():
    with pytest.raises(ValueError):
        SocrataSource().fetch(window_days=0)
    with pytest.raises(ValueError):
        SocrataSource().fetch(limit=0)


def _paged_source(pages):
    source = SocrataSource()
    calls = iter(pages)
    source._fetch_page = lambda where, limit, offset: next(calls, [])
    return source


def test_fetch_paginates_until_a_short_page():
    full_page = [dict(SOCRATA_ROW, id=f"N{i}") for i in range(3)]
    short_page = [dict(SOCRATA_ROW, id="N-last")]
    source = _paged_source([full_page, short_page])
    # force a tiny page size so two _fetch_page calls are needed
    import permitpulse.sources as mod

    original_page = mod._PAGE_SIZE
    mod._PAGE_SIZE = 3
    try:
        snapshot = source.fetch(window_days=30, limit=10)
    finally:
        mod._PAGE_SIZE = original_page
    assert len(snapshot.records) == 4
    assert snapshot.source == "socrata_live"


def test_fetch_stops_at_the_requested_limit():
    page = [dict(SOCRATA_ROW, id=f"N{i}") for i in range(20)]
    source = _paged_source([page])
    snapshot = source.fetch(window_days=30, limit=5)
    assert len(snapshot.records) == 5


def test_fetch_raises_when_the_window_holds_no_permits():
    source = _paged_source([[]])
    with pytest.raises(PermitDataError, match="no permits"):
        source.fetch(window_days=30, limit=5)


def test_fetch_reports_the_date_range_it_actually_got():
    rows = [
        dict(SOCRATA_ROW, id="N1", issue_date="2026-08-01T00:00:00.000"),
        dict(SOCRATA_ROW, id="N2", issue_date="2026-08-18T00:00:00.000"),
    ]
    source = _paged_source([rows])
    snapshot = source.fetch(window_days=30, limit=10)
    assert snapshot.date_range == ("2026-08-01", "2026-08-18")


# -- the committed fixture ---------------------------------------------------


def test_the_shipped_fixture_parses_into_real_looking_records():
    snapshot = FixtureSource().fetch()
    assert 30 <= len(snapshot.records) <= 50
    assert snapshot.source == "fixture_sample"
    areas = {r.community_area_code for r in snapshot.records}
    assert len(areas) >= 5
    for record in snapshot.records:
        assert record.record_id and record.permit_number
        assert len(record.issue_date) == 10 and record.issue_date[4] == "-"


def test_the_fixture_never_pretends_to_be_a_live_query():
    note = FixtureSource().fetch().note
    assert "DEMO DATA" in note
    assert "not a live query" in note


def test_fixture_source_honours_the_limit():
    assert len(FixtureSource().fetch(limit=2).records) == 2


def test_a_missing_fixture_file_is_a_clear_error(tmp_path):
    with pytest.raises(PermitDataError, match="sample fixture"):
        FixtureSource(path=tmp_path / "gone.json").fetch()


def test_an_empty_fixture_file_is_refused(tmp_path):
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({"records": []}))
    with pytest.raises(PermitDataError, match="no records"):
        FixtureSource(path=path).fetch()


def test_the_fixture_ships_inside_the_package():
    assert FIXTURE_PATH.is_file()


# -- source selection ---------------------------------------------------------


def test_get_source_defaults_to_fixture(monkeypatch):
    monkeypatch.delenv("PERMITPULSE_LIVE", raising=False)
    assert isinstance(get_source(), FixtureSource)


def test_get_source_switches_to_live_on_the_flag(monkeypatch):
    monkeypatch.setenv("PERMITPULSE_LIVE", "1")
    assert isinstance(get_source(), SocrataSource)


def test_get_source_requires_exactly_the_value_one(monkeypatch):
    monkeypatch.setenv("PERMITPULSE_LIVE", "true")
    assert isinstance(get_source(), FixtureSource)


# -- snapshot cache -----------------------------------------------------------


def _sample_record(record_id="N-1"):
    return PermitRecord(
        record_id=record_id,
        permit_number="B1",
        permit_status="ACTIVE",
        permit_type="PERMIT - NEW CONSTRUCTION",
        issue_date="2026-08-18",
        application_start_date="2026-07-01",
        processing_time_days=5.0,
        work_type="New Construction",
        work_description="desc",
        reported_cost=1000.0,
        community_area_code="71",
        ward="17",
        latitude=41.7,
        longitude=-87.6,
        address="1 MAIN ST",
    )


def test_snapshot_round_trips_through_disk(tmp_path):
    snapshot = Snapshot(
        records=[_sample_record()],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-08-18", "2026-08-18"),
        source="fixture_sample",
        note="from a fixture",
    )
    path = save_snapshot(snapshot, tmp_path / "snap.json")
    reloaded = load_snapshot(path)
    assert reloaded is not None
    assert reloaded.date_range == ("2026-08-18", "2026-08-18")
    assert reloaded.source == "fixture_sample"
    assert reloaded.records[0].record_id == "N-1"
    assert reloaded.records[0].community_area_name == "Auburn Gresham"


def test_load_snapshot_returns_none_only_when_there_is_no_cache(tmp_path):
    assert load_snapshot(tmp_path / "nope.json") is None


def test_corrupt_snapshot_raises_instead_of_looking_like_no_snapshot(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(PermitDataError, match="unreadable"):
        load_snapshot(bad)


def test_record_from_dict_rejects_records_with_no_identity():
    with pytest.raises(ValueError, match="record_id or issue_date"):
        PermitRecord.from_dict({"permit_number": "orphan"})


def test_record_round_trips_through_json():
    original = _sample_record()
    clone = PermitRecord.from_dict(json.loads(json.dumps(original.to_dict())))
    assert clone == original


def test_no_app_token_is_baked_into_the_source():
    from pathlib import Path

    import permitpulse.sources as mod

    text = Path(mod.__file__).read_text()
    assert 'os.environ.get("SOCRATA_APP_TOKEN"' in text


# -- multi-city: NYC ------------------------------------------------------------


def test_area_display_name_resolves_chicago_codes_through_the_lookup():
    assert _area_display_name("chicago", "71") == "Auburn Gresham"
    assert _area_display_name("chicago", "999") == "Unknown (999)"
    assert _area_display_name("chicago", None) == "Unknown"


def test_area_display_name_returns_nyc_area_text_as_is():
    # NYC's area field (gis_nta_name) is already a readable name -- no lookup.
    assert _area_display_name("nyc", "Midtown-Times Square") == "Midtown-Times Square"
    assert _area_display_name("nyc", None) == "Unknown"


NYC_ROW = {
    "borough": "Manhattan",
    "job_filing_number": "M01370146-I1",
    "work_permit": "M01370146-I1-SH",
    "filing_reason": "Initial Permit",
    "permit_status": "Permit Issued",
    "work_type": "Sidewalk Shed",
    "approved_date": "2026-06-01T00:00:00.000",
    "issued_date": "2026-06-15T00:00:00.000",
    "house_no": "200",
    "street_name": "W 44 STREET",
    "zip_code": "10019",
    "latitude": "40.7577",
    "longitude": "-73.9857",
    "nta": "Midtown-Times Square",
    "job_description": "INSTALLATION OF A SIDEWALK SHED.",
    "estimated_job_costs": "9000",
}


def test_to_record_nyc_maps_a_real_shaped_row():
    record = _to_record_nyc(NYC_ROW)
    assert record is not None
    assert record.record_id == "M01370146-I1-SH"
    assert record.permit_number == "M01370146-I1"
    assert record.permit_status == "Permit Issued"
    assert record.permit_type == "Sidewalk Shed"
    assert record.issue_date == "2026-06-15"
    assert record.application_start_date == "2026-06-01"
    assert record.processing_time_days == 14.0
    assert record.reported_cost == 9000.0
    assert record.work_description == "INSTALLATION OF A SIDEWALK SHED."
    assert record.community_area_code == "Midtown-Times Square"
    assert record.community_area_name == "Midtown-Times Square"
    assert record.ward is None
    assert record.address == "200 W 44 STREET"
    assert record.city_id == "nyc"


def test_to_record_nyc_rejects_rows_without_identity():
    assert _to_record_nyc({}) is None
    assert _to_record_nyc({"work_permit": "1"}) is None


def test_get_source_for_nyc_defaults_to_the_nyc_fixture(monkeypatch):
    monkeypatch.delenv("PERMITPULSE_LIVE", raising=False)
    source = get_source("nyc")
    assert isinstance(source, FixtureSource)
    assert source.city.city_id == "nyc"
    snapshot = source.fetch()
    assert snapshot.city_id == "nyc"
    assert snapshot.records
    for record in snapshot.records:
        assert record.city_id == "nyc"
    # this dataset (rbx6-tga4) has a real cost field, unlike the old one
    assert any(r.reported_cost is not None for r in snapshot.records)


def test_the_nyc_fixture_spans_multiple_boroughs_and_permit_types():
    snapshot = get_source("nyc").fetch()
    areas = {r.community_area_code for r in snapshot.records}
    types = {r.permit_type for r in snapshot.records}
    assert len(areas) >= 5
    assert len(types) >= 2


def test_get_source_rejects_an_unregistered_city():
    with pytest.raises(PermitDataError, match="Unknown city"):
        get_source("los-angeles")


def test_get_source_switches_to_live_socrata_for_nyc(monkeypatch):
    monkeypatch.setenv("PERMITPULSE_LIVE", "1")
    source = get_source("nyc")
    assert isinstance(source, SocrataSource)
    assert source.city.socrata_url == "https://data.cityofnewyork.us/resource/rbx6-tga4.json"
    assert source._date_field == "issued_date"


def test_socrata_source_uses_the_citys_own_domain_and_date_field():
    captured = {}

    class _S:
        def get(self, url, params=None, headers=None, timeout=None):
            captured.update(url=url, params=params)
            return _Resp(body=[])

    SocrataSource(NYC, session=_S())._fetch_page("issued_date > '2026-01-01'", 10, 0)
    assert captured["url"] == "https://data.cityofnewyork.us/resource/rbx6-tga4.json"
    assert captured["params"]["$order"] == "issued_date DESC"


def test_get_source_raises_clearly_for_a_facts_only_city_with_no_dataset(monkeypatch):
    monkeypatch.delenv("PERMITPULSE_LIVE", raising=False)
    with pytest.raises(PermitDataError, match="no permit dataset"):
        get_source("greenwood_in")


def test_snapshot_carries_city_id_through_a_round_trip(tmp_path):
    snapshot = Snapshot(
        records=[_sample_record()],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-08-18", "2026-08-18"),
        source="fixture_sample",
        city_id="nyc",
    )
    path = save_snapshot(snapshot, tmp_path / "snap.json")
    reloaded = load_snapshot(path)
    assert reloaded.city_id == "nyc"


def test_snapshot_path_is_per_city():
    assert snapshot_path("chicago").name == "snapshot_chicago.json"
    assert snapshot_path("nyc").name == "snapshot_nyc.json"
    assert snapshot_path("chicago") != snapshot_path("nyc")


def test_default_city_id_is_chicago_when_nothing_is_cached(tmp_path, monkeypatch):
    import permitpulse.sources as mod

    monkeypatch.setattr(mod, "CACHE_DIR", tmp_path / "nowhere")
    assert default_city_id() == "chicago"


def test_default_city_id_picks_the_most_recently_cached_city(tmp_path, monkeypatch):
    import time

    import permitpulse.sources as mod

    monkeypatch.setattr(mod, "CACHE_DIR", tmp_path)
    (tmp_path / "snapshot_chicago.json").write_text("{}")
    time.sleep(0.01)
    (tmp_path / "snapshot_nyc.json").write_text("{}")
    assert default_city_id() == "nyc"


# -- multi-city zip matching (cities.py) -----------------------------------


def test_match_city_by_zip_finds_chicago():
    assert match_city_by_zip("60602").city_id == "chicago"


def test_match_city_by_zip_finds_nyc():
    assert match_city_by_zip("10019").city_id == "nyc"


def test_match_city_by_zip_finds_greenwood_in():
    assert match_city_by_zip("46142").city_id == "greenwood_in"
    assert match_city_by_zip("46143").city_id == "greenwood_in"


def test_match_city_by_zip_returns_none_for_an_unregistered_zip():
    assert match_city_by_zip("90001") is None
