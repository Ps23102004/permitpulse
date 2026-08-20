"""HTTP surface: GET /api/rollups and static serving."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import pytest

from permitpulse.server import Handler, _resolve_city_id
from permitpulse.sources import PermitDataError, PermitRecord, Snapshot


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, body


def _sample_record():
    return PermitRecord(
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


@pytest.fixture
def cached_snapshot():
    snap = Snapshot(
        records=[_sample_record()],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-15", "2026-06-15"),
        source="fixture_sample",
        note="demo note",
    )
    with patch("permitpulse.server.load_snapshot", return_value=snap):
        yield snap


def test_rollups_endpoint_returns_a_computed_payload(base_url, cached_snapshot):
    status, body = _get(f"{base_url}/api/rollups")
    assert status == 200
    assert body["scope"]["source"] == "fixture_sample"
    assert body["scope"]["permit_count"] == 1
    assert body["by_area"][0]["community_area_name"] == "Auburn Gresham"


def test_rollups_without_a_cached_snapshot_says_so_instead_of_fetching(base_url):
    with patch("permitpulse.server.load_snapshot", return_value=None):
        status, body = _get(f"{base_url}/api/rollups")
    assert status == 503
    assert "permitpulse fetch" in body["error"]


def test_rollups_with_an_empty_cached_snapshot_is_also_refused(base_url):
    empty = Snapshot(records=[], fetched_at="x", date_range=("a", "b"), source="fixture_sample")
    with patch("permitpulse.server.load_snapshot", return_value=empty):
        status, body = _get(f"{base_url}/api/rollups")
    assert status == 503
    assert "error" in body


def test_corrupt_cache_surfaces_as_an_error(base_url):
    with patch(
        "permitpulse.server.load_snapshot",
        side_effect=PermitDataError("The snapshot at /x is unreadable"),
    ):
        status, body = _get(f"{base_url}/api/rollups")
    assert status == 503
    assert "unreadable" in body["error"]


def test_unknown_api_route_is_404(base_url):
    status, body = _get(f"{base_url}/api/nope")
    assert status == 404
    assert "error" in body


def test_static_serving_refuses_path_traversal(base_url):
    status, _ = _get(f"{base_url}/../../etc/passwd")
    assert status == 404


def test_root_serves_the_app_page(base_url):
    with urllib.request.urlopen(f"{base_url}/", timeout=10) as resp:
        assert resp.status == 200
        assert b"PermitPulse" in resp.read()


def test_theme_css_is_served(base_url):
    with urllib.request.urlopen(f"{base_url}/theme.css", timeout=10) as resp:
        assert resp.status == 200


# -- multi-city routing ---------------------------------------------------------


def _nyc_sample_record():
    return PermitRecord(
        record_id="NYC1",
        permit_number="J1",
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


def test_rollups_for_an_unknown_city_query_param_is_a_clean_400(base_url):
    status, body = _get(f"{base_url}/api/rollups?city=atlantis")
    assert status == 400
    assert "Unknown city" in body["error"]


def test_rollups_uses_the_city_specific_snapshot_path(base_url):
    nyc_snap = Snapshot(
        records=[_nyc_sample_record()],
        fetched_at="2026-08-19T00:00:00Z",
        date_range=("2026-06-15", "2026-06-15"),
        source="fixture_sample",
        note="nyc demo",
        city_id="nyc",
    )

    def _fake_load(path):
        return nyc_snap if "nyc" in str(path) else None

    with patch("permitpulse.server.load_snapshot", side_effect=_fake_load):
        status, body = _get(f"{base_url}/api/rollups?city=nyc")
    assert status == 200
    assert body["scope"]["city"] == "nyc"
    assert body["scope"]["has_cost_field"] is True
    assert body["cost_summary"]["total_reported_cost"] == 9000.0


# -- _resolve_city_id ------------------------------------------------------------


def test_resolve_city_id_prefers_an_explicit_query_param():
    assert _resolve_city_id({"city": ["nyc"]}) == "nyc"


def test_resolve_city_id_rejects_an_unregistered_explicit_city():
    assert _resolve_city_id({"city": ["atlantis"]}) is None


def test_resolve_city_id_detects_nyc_from_a_zip_in_the_question():
    assert _resolve_city_id({}, "I want to renovate my apartment, my zip is 10019") == "nyc"


def test_resolve_city_id_detects_chicago_from_a_zip_in_the_question():
    assert _resolve_city_id({}, "permit question about 60602") == "chicago"


def test_resolve_city_id_falls_back_to_the_default_when_zip_matches_nothing():
    with patch("permitpulse.server.default_city_id", return_value="chicago"):
        assert _resolve_city_id({}, "my zip is 90001") == "chicago"


def test_resolve_city_id_detects_greenwood_from_a_zip_in_the_question():
    assert _resolve_city_id({}, "shed permit question, my zip is 46142") == "greenwood_in"


# -- rollups for a facts-only city with no dataset (Greenwood, IN) -------------


def test_rollups_for_a_facts_only_city_returns_no_dataset_not_a_500_or_fake_data(base_url):
    status, body = _get(f"{base_url}/api/rollups?city=greenwood_in")
    assert status == 200
    assert body["scope"]["city"] == "greenwood_in"
    assert body["scope"]["has_dataset"] is False
    assert "by_area" not in body
    assert "cost_summary" not in body


# -- /api/ask for a facts-only city with no dataset (Greenwood, IN) ------------


def _post(url: str, payload: dict):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_ask_works_for_a_facts_only_city_without_a_cached_snapshot(base_url):
    with patch("permitpulse.server.OllamaBackend") as fake_backend_cls:
        fake_backend_cls.return_value.model = "gemma4:e2b-mlx"
        fake_backend_cls.return_value.complete.return_value = "A permit is required for a shed."
        status, body = _post(
            f"{base_url}/api/ask?city=greenwood_in",
            {"question": "I want to build a shed, my zip is 46142"},
        )
    assert status == 200
    assert body["city"] == "greenwood_in"
    assert body["matched_permits"] == []
