"""Pure rollup functions -- no I/O, no network."""

from __future__ import annotations

from permitpulse.cities import CHICAGO, CITIES, GREENWOOD_IN, CityConfig
from permitpulse.rollups import (
    area_cost_totals,
    breakdown_by_type,
    build_rollups,
    cost_summary,
    counts_by_area,
    month_over_month,
    monthly_counts,
    no_dataset_scope,
    top_permit_type_by_area,
)
from permitpulse.sources import PermitRecord, Snapshot


def _record(**overrides) -> PermitRecord:
    defaults = dict(
        record_id="N1",
        permit_number="B1",
        permit_status="ACTIVE",
        permit_type="PERMIT - NEW CONSTRUCTION",
        issue_date="2026-06-15",
        application_start_date="2026-05-01",
        processing_time_days=10.0,
        work_type="New Construction",
        work_description="desc",
        reported_cost=10000.0,
        community_area_code="71",
        ward="17",
        latitude=41.7,
        longitude=-87.6,
        address="1 MAIN ST",
    )
    defaults.update(overrides)
    return PermitRecord(**defaults)


# -- counts_by_area -----------------------------------------------------------


def test_counts_by_area_groups_and_sorts_descending():
    records = [
        _record(record_id="1", community_area_code="71"),
        _record(record_id="2", community_area_code="71"),
        _record(record_id="3", community_area_code="25"),
    ]
    rows = counts_by_area(records)
    assert rows[0] == {
        "community_area_code": "71",
        "community_area_name": "Auburn Gresham",
        "permit_count": 2,
    }
    assert rows[1]["community_area_code"] == "25"
    assert rows[1]["permit_count"] == 1


def test_counts_by_area_buckets_missing_codes_as_unknown():
    rows = counts_by_area([_record(community_area_code=None)])
    assert rows[0]["community_area_code"] is None
    assert rows[0]["community_area_name"] == "Unknown"


def test_counts_by_area_empty_input():
    assert counts_by_area([]) == []


# -- cost_summary --------------------------------------------------------------


def test_cost_summary_totals_and_medians():
    records = [
        _record(record_id="1", reported_cost=1000.0),
        _record(record_id="2", reported_cost=3000.0),
        _record(record_id="3", reported_cost=5000.0),
    ]
    summary = cost_summary(records)
    assert summary["total_reported_cost"] == 9000.0
    assert summary["median_reported_cost"] == 3000.0
    assert summary["permits_with_cost"] == 3
    assert summary["permits_without_cost"] == 0


def test_cost_summary_excludes_records_with_no_cost_rather_than_treating_as_zero():
    records = [
        _record(record_id="1", reported_cost=1000.0),
        _record(record_id="2", reported_cost=None),
    ]
    summary = cost_summary(records)
    assert summary["total_reported_cost"] == 1000.0
    assert summary["median_reported_cost"] == 1000.0
    assert summary["permits_with_cost"] == 1
    assert summary["permits_without_cost"] == 1


def test_cost_summary_of_empty_list_is_zero_not_an_error():
    summary = cost_summary([])
    assert summary["total_reported_cost"] == 0.0
    assert summary["median_reported_cost"] == 0.0


# -- breakdown_by_type ----------------------------------------------------------


def test_breakdown_by_type_counts_and_sorts_descending():
    records = [
        _record(record_id="1", permit_type="PERMIT - SIGNS"),
        _record(record_id="2", permit_type="PERMIT - SIGNS"),
        _record(record_id="3", permit_type="PERMIT - NEW CONSTRUCTION"),
    ]
    rows = breakdown_by_type(records)
    assert rows[0] == {"permit_type": "PERMIT - SIGNS", "permit_count": 2}
    assert rows[1] == {"permit_type": "PERMIT - NEW CONSTRUCTION", "permit_count": 1}


def test_breakdown_by_type_labels_a_blank_type_as_unknown():
    rows = breakdown_by_type([_record(permit_type="")])
    assert rows[0]["permit_type"] == "Unknown"


# -- monthly_counts / month_over_month ------------------------------------------


def test_monthly_counts_buckets_by_month_chronologically():
    records = [
        _record(record_id="1", issue_date="2026-06-01"),
        _record(record_id="2", issue_date="2026-06-15"),
        _record(record_id="3", issue_date="2026-07-02"),
    ]
    rows = monthly_counts(records)
    assert rows == [
        {"month": "2026-06", "permit_count": 2},
        {"month": "2026-07", "permit_count": 1},
    ]


def test_monthly_counts_skips_unparseable_dates():
    assert monthly_counts([_record(issue_date="")]) == []


def test_month_over_month_first_month_has_no_delta():
    records = [_record(issue_date="2026-06-01")]
    trend = month_over_month(records)
    assert trend == [{"month": "2026-06", "permit_count": 1, "delta_from_prior_month": None}]


def test_month_over_month_computes_deltas_between_consecutive_months():
    records = (
        [_record(record_id=f"a{i}", issue_date="2026-06-01") for i in range(2)]
        + [_record(record_id=f"b{i}", issue_date="2026-07-01") for i in range(5)]
    )
    trend = month_over_month(records)
    assert trend == [
        {"month": "2026-06", "permit_count": 2, "delta_from_prior_month": None},
        {"month": "2026-07", "permit_count": 5, "delta_from_prior_month": 3},
    ]


def test_month_over_month_delta_can_be_negative():
    records = (
        [_record(record_id=f"a{i}", issue_date="2026-06-01") for i in range(5)]
        + [_record(record_id="b0", issue_date="2026-07-01")]
    )
    trend = month_over_month(records)
    assert trend[-1] == {"month": "2026-07", "permit_count": 1, "delta_from_prior_month": -4}


# -- area_cost_totals / top_permit_type_by_area ---------------------------------


def test_area_cost_totals_sums_and_sorts_by_total_cost_descending():
    records = [
        _record(record_id="1", community_area_code="71", reported_cost=1000.0),
        _record(record_id="2", community_area_code="25", reported_cost=5000.0),
        _record(record_id="3", community_area_code="25", reported_cost=5000.0),
    ]
    rows = area_cost_totals(records)
    assert rows[0]["community_area_code"] == "25"
    assert rows[0]["total_reported_cost"] == 10000.0
    assert rows[0]["median_reported_cost"] == 5000.0
    assert rows[1]["community_area_code"] == "71"


def test_area_cost_totals_ignores_records_with_no_cost():
    rows = area_cost_totals([_record(reported_cost=None)])
    assert rows == []


def test_top_permit_type_by_area_picks_the_most_common():
    records = [
        _record(record_id="1", community_area_code="71", permit_type="PERMIT - SIGNS"),
        _record(record_id="2", community_area_code="71", permit_type="PERMIT - SIGNS"),
        _record(record_id="3", community_area_code="71", permit_type="PERMIT - NEW CONSTRUCTION"),
    ]
    assert top_permit_type_by_area(records)["71"] == "PERMIT - SIGNS"


# -- build_rollups (the combined payload) ---------------------------------------


def test_build_rollups_combines_everything_and_carries_scope():
    snapshot = Snapshot(
        records=[
            _record(record_id="1", community_area_code="71", permit_type="PERMIT - SIGNS"),
            _record(record_id="2", community_area_code="25", reported_cost=2000.0),
        ],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-06-15"),
        source="fixture_sample",
        note="demo note",
    )
    payload = build_rollups(snapshot)
    assert payload["scope"] == {
        "city": "chicago",
        "city_display_name": "Chicago",
        "source": "fixture_sample",
        "snapshot_date_range": ["2026-06-01", "2026-06-15"],
        "note": "demo note",
        "fetched_at": "2026-08-19T00:00:00Z",
        "permit_count": 2,
        "has_cost_field": True,
        "official_resources": [list(pair) for pair in CHICAGO.official_resources],
    }
    assert len(payload["by_area"]) == 2
    assert all("top_permit_type" in row for row in payload["by_area"])
    assert payload["cost_summary"]["permits_with_cost"] == 2
    assert payload["by_permit_type"]
    assert payload["monthly_trend"]
    assert payload["cost_by_area"]


def test_build_rollups_on_an_empty_snapshot_does_not_crash():
    snapshot = Snapshot(records=[], fetched_at="x", date_range=("a", "b"), source="fixture_sample")
    payload = build_rollups(snapshot)
    assert payload["by_area"] == []
    assert payload["cost_summary"]["total_reported_cost"] == 0.0
    assert payload["scope"]["permit_count"] == 0


# -- multi-city: a city with no cost field (NYC) --------------------------------


def _nyc_record(**overrides) -> PermitRecord:
    defaults = dict(
        record_id="NYC1",
        permit_number="J1",
        permit_status="ISSUED",
        permit_type="NB",
        issue_date="2026-06-15",
        application_start_date="2026-05-01",
        processing_time_days=45.0,
        work_type="OT",
        work_description="job type A2",
        reported_cost=None,
        community_area_code="Midtown-Times Square",
        ward=None,
        latitude=40.75,
        longitude=-73.98,
        address="200 W 44 STREET",
        city_id="nyc",
    )
    defaults.update(overrides)
    return PermitRecord(**defaults)


def test_cost_summary_is_none_for_a_city_with_no_cost_field():
    assert cost_summary([_nyc_record()], has_cost_field=False) is None


def test_area_cost_totals_is_none_for_a_city_with_no_cost_field():
    assert area_cost_totals([_nyc_record()], has_cost_field=False) is None


def test_build_rollups_shows_cost_for_nyc_and_uses_the_readable_area_name_as_is():
    # NYC's current dataset (rbx6-tga4) has a real cost field.
    snapshot = Snapshot(
        records=[
            _nyc_record(reported_cost=9000.0),
            _nyc_record(record_id="NYC2", community_area_code="Astoria", reported_cost=15000.0),
        ],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-06-15"),
        source="fixture_sample",
        note="nyc demo",
        city_id="nyc",
    )
    payload = build_rollups(snapshot)
    assert payload["scope"]["city"] == "nyc"
    assert payload["scope"]["has_cost_field"] is True
    assert payload["cost_summary"]["total_reported_cost"] == 24000.0
    assert payload["cost_by_area"] is not None
    names = {row["community_area_code"]: row["community_area_name"] for row in payload["by_area"]}
    # nta is already readable text -- no code->name lookup, no "Unknown (...)".
    assert names["Midtown-Times Square"] == "Midtown-Times Square"
    assert names["Astoria"] == "Astoria"


# NYC no longer has a no-cost-field dataset -- this exercises the still-generic,
# reusable has_cost_field=False path with a synthetic city instead.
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


def test_build_rollups_omits_cost_for_a_city_with_no_cost_field(monkeypatch):
    monkeypatch.setitem(CITIES, "testcity", _NO_COST_CITY)
    snapshot = Snapshot(
        records=[_nyc_record(city_id="testcity")],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-06-15"),
        source="fixture_sample",
        city_id="testcity",
    )
    payload = build_rollups(snapshot)
    assert payload["scope"]["has_cost_field"] is False
    assert payload["cost_summary"] is None
    assert payload["cost_by_area"] is None


# -- no_dataset_scope (facts-only cities, e.g. Greenwood, IN) -------------------


def test_no_dataset_scope_flags_has_dataset_false():
    payload = no_dataset_scope(GREENWOOD_IN)
    assert payload["scope"]["city"] == "greenwood_in"
    assert payload["scope"]["has_dataset"] is False
    assert "by_area" not in payload
    assert "cost_summary" not in payload
    assert GREENWOOD_IN.display_name in payload["scope"]["note"]
