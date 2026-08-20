"""CLI surface."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from permitpulse.cli import app
from permitpulse.sources import FixtureSource, PermitDataError, PermitRecord, Snapshot, SocrataSource

runner = CliRunner()


def _record(record_id="N1"):
    return PermitRecord(
        record_id=record_id,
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


def _snapshot(source="fixture_sample", count=3):
    return Snapshot(
        records=[_record(f"N{i}") for i in range(count)],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-08-18"),
        source=source,
        note="a note",
    )


def test_fetch_reports_what_it_cached():
    fake_source = MagicMock(spec=FixtureSource)
    fake_source.source_id = FixtureSource.source_id
    fake_source.fetch.return_value = _snapshot(count=7)
    with patch("permitpulse.cli.get_source", return_value=fake_source), patch(
        "permitpulse.cli.save_snapshot"
    ):
        result = runner.invoke(app, ["fetch", "--limit", "99"])
    assert result.exit_code == 0
    assert "Cached" in result.stdout and "7" in result.stdout


def test_fetch_says_out_loud_when_serving_the_demo_fixture():
    fake_source = MagicMock(spec=FixtureSource)
    fake_source.source_id = FixtureSource.source_id
    fake_source.fetch.return_value = _snapshot()
    with patch("permitpulse.cli.get_source", return_value=fake_source), patch(
        "permitpulse.cli.save_snapshot"
    ):
        result = runner.invoke(app, ["fetch"])
    assert result.exit_code == 0
    assert "PERMITPULSE_LIVE is not set" in result.stdout


def test_fetch_surfaces_data_errors():
    fake_source = MagicMock(spec=SocrataSource)
    fake_source.source_id = SocrataSource.source_id
    fake_source.fetch.side_effect = PermitDataError("Socrata is down")
    with patch("permitpulse.cli.get_source", return_value=fake_source):
        result = runner.invoke(app, ["fetch"])
    assert result.exit_code == 1
    assert "Socrata is down" in result.output


def test_rollups_json_outputs_the_computed_payload():
    snap = _snapshot()
    with patch("permitpulse.cli.load_snapshot", return_value=snap):
        result = runner.invoke(app, ["rollups", "--json"])
    assert result.exit_code == 0
    body = json.loads(result.stdout)
    assert body["scope"]["source"] == "fixture_sample"


def test_rollups_without_a_snapshot_fails_clearly():
    with patch("permitpulse.cli.load_snapshot", return_value=None):
        result = runner.invoke(app, ["rollups"])
    assert result.exit_code == 1
    assert "permitpulse fetch" in result.output


def test_rollups_human_output_shows_the_table():
    snap = _snapshot()
    with patch("permitpulse.cli.load_snapshot", return_value=snap):
        result = runner.invoke(app, ["rollups"])
    assert result.exit_code == 0
    assert "Permits by community area" in result.stdout


# -- multi-city --------------------------------------------------------------


def _nyc_snapshot(count=3):
    records = [
        PermitRecord(
            record_id=f"NYC{i}",
            permit_number=f"J{i}",
            permit_status="Permit Issued",
            permit_type="Sidewalk Shed",
            issue_date="2026-06-15",
            application_start_date="2026-05-01",
            processing_time_days=45.0,
            work_type="Sidewalk Shed",
            work_description="INSTALLATION OF A SIDEWALK SHED.",
            reported_cost=9000.0,
            community_area_code="Midtown-Times Square",
            ward=None,
            latitude=40.75,
            longitude=-73.98,
            address="200 W 44 STREET",
            city_id="nyc",
        )
        for i in range(count)
    ]
    return Snapshot(
        records=records,
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-01", "2026-08-18"),
        source="fixture_sample",
        note="a nyc note",
        city_id="nyc",
    )


def test_fetch_rejects_an_unknown_city():
    result = runner.invoke(app, ["fetch", "--city", "atlantis"])
    assert result.exit_code == 1
    assert "Unknown city" in result.output


def test_rollups_rejects_an_unknown_city():
    result = runner.invoke(app, ["rollups", "--city", "atlantis"])
    assert result.exit_code == 1
    assert "Unknown city" in result.output


def test_rollups_for_nyc_shows_real_cost_data():
    # NYC's current dataset (rbx6-tga4) has a real cost field, unlike the old one.
    snap = _nyc_snapshot()
    with patch("permitpulse.cli.load_snapshot", return_value=snap):
        result = runner.invoke(app, ["rollups", "--city", "nyc"])
    assert result.exit_code == 0
    assert "not available" not in result.stdout.lower()
    assert "reported cost" in result.stdout.lower()


def test_rollups_json_for_nyc_has_real_cost_data():
    snap = _nyc_snapshot()
    with patch("permitpulse.cli.load_snapshot", return_value=snap):
        result = runner.invoke(app, ["rollups", "--city", "nyc", "--json"])
    assert result.exit_code == 0
    body = json.loads(result.stdout)
    assert body["cost_summary"]["total_reported_cost"] == 27000.0
    assert body["cost_by_area"] is not None


# -- facts-only city with no dataset (Greenwood, IN) ---------------------------


def test_fetch_fails_clearly_for_a_facts_only_city():
    result = runner.invoke(app, ["fetch", "--city", "greenwood_in"])
    assert result.exit_code == 1
    assert "no permit dataset" in result.output.lower()


def test_rollups_for_a_facts_only_city_says_so_instead_of_crashing():
    result = runner.invoke(app, ["rollups", "--city", "greenwood_in"])
    assert result.exit_code == 0
    assert "does not publish a queryable permit-record dataset" in result.output


def test_rollups_json_for_a_facts_only_city_flags_has_dataset_false():
    result = runner.invoke(app, ["rollups", "--city", "greenwood_in", "--json"])
    assert result.exit_code == 0
    body = json.loads(result.stdout)
    assert body["scope"]["has_dataset"] is False
    assert "by_area" not in body
