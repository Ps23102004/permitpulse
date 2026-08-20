"""The one test file that talks to the real Chicago Socrata API.

Marked `network` so `pytest -m "not network"` skips it and the rest of the
suite needs no network access at all. Unlike PatentPulse's EPO OPS test this
needs no credentials -- the Socrata SODA API is open -- so it isn't gated
behind an env-var skipif, only behind the marker.

    pytest tests/test_sources_live.py -v
"""

from __future__ import annotations

import pytest

from permitpulse.cities import NYC
from permitpulse.sources import SocrataSource

pytestmark = pytest.mark.network


def test_live_fetch_returns_real_permit_records():
    snapshot = SocrataSource().fetch(window_days=90, limit=10)
    assert snapshot.records
    assert snapshot.source == "socrata_live"
    assert snapshot.fetched_at.endswith("Z")
    for record in snapshot.records:
        assert record.record_id and record.permit_number
        assert len(record.issue_date) == 10


def test_live_fetch_returns_real_nyc_permit_records():
    # NYC migrated 2026-08-19 to rbx6-tga4 ("DOB NOW: Build - Approved
    # Permits") -- confirmed live through 2026-08-18, unlike the old
    # ipu4-2q9a dataset (stale since 2020-06-05, see git history). A normal
    # window works fine now; this dataset also has real cost data.
    snapshot = SocrataSource(NYC).fetch(window_days=90, limit=10)
    assert snapshot.records
    assert snapshot.source == "socrata_live"
    assert snapshot.city_id == "nyc"
    for record in snapshot.records:
        assert record.record_id and record.permit_number
        assert len(record.issue_date) == 10
    assert any(r.reported_cost is not None for r in snapshot.records)
