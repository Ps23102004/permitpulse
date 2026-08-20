"""Where building-permit records come from.

`DataSource` is the seam. Two implementations live here:

* `FixtureSource` -- what runs today. A small, committed set of real permit
  records pulled live from each city's Socrata API and checked into the repo.
  Demo data, honestly labelled as such.
* `SocrataSource` -- a city's live Socrata SODA API for its building-permits
  dataset. No auth required for reasonable volumes; an optional
  `SOCRATA_APP_TOKEN` raises the rate limit.

Both take a `CityConfig` (see `permitpulse.cities`) so the same source classes
serve every registered city -- there is nothing Chicago-specific left in this
module except the two cities' own row-mapping functions, which exist because
each city's Socrata dataset has genuinely different field names.

`get_source(city_id)` switches between fixture/live on `PERMITPULSE_LIVE=1` --
unlike PatentPulse's EPO source, this API needs no credentials, so
presence-of-a-key isn't a natural switch and an explicit opt-in env var is
used instead.
"""

from __future__ import annotations

import json
import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from permitpulse.cities import CHICAGO, CITIES, DEFAULT_CITY_ID, CHICAGO_COMMUNITY_AREAS, CityConfig

CACHE_DIR = Path.home() / ".permitpulse"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE_PATH = FIXTURE_DIR / "sample_permits.json"  # kept for backward compat (Chicago's)

DEFAULT_WINDOW_DAYS = 365
DEFAULT_LIMIT = 1000
_PAGE_SIZE = 1000

logger = logging.getLogger(__name__)


class PermitDataError(Exception):
    """Raised when a data source cannot produce records."""


def community_area_name(code: str | None) -> str:
    """Resolve a Chicago numeric community-area code to its name.

    Chicago-specific -- kept for backward compatibility. Other cities resolve
    their area name through `PermitRecord.community_area_name`, which knows
    which city produced the record.
    """
    if not code:
        return "Unknown"
    return CHICAGO_COMMUNITY_AREAS.get(str(code), f"Unknown ({code})")


def _area_display_name(city_id: str, code: str | None) -> str:
    """Resolve `code` to a display name using `city_id`'s area lookup.

    Chicago's area field is a numeric code needing `area_lookup`. NYC's
    (`gis_nta_name`) is already a readable name, so with no `area_lookup` the
    code is returned as-is.
    """
    if not code:
        return "Unknown"
    city = CITIES.get(city_id)
    if city is not None and city.area_lookup:
        return city.area_lookup.get(str(code), f"Unknown ({code})")
    return str(code)


# -- the record and snapshot shapes ------------------------------------------


@dataclass
class PermitRecord:
    """One building permit, trimmed to what a trend rollup needs.

    `community_area_code`/`community_area_name` keep their Chicago-era names
    (least-breaking: every test and consumer already uses them) but now
    resolve generically via `city_id` -- for Chicago that's a code looked up
    in `CHICAGO_COMMUNITY_AREAS`, for NYC it's already `gis_nta_name`'s
    readable text, returned as-is.
    """

    record_id: str
    permit_number: str
    permit_status: str
    permit_type: str
    issue_date: str
    application_start_date: str | None
    processing_time_days: float | None
    work_type: str | None
    work_description: str
    reported_cost: float | None
    community_area_code: str | None
    ward: str | None
    latitude: float | None
    longitude: float | None
    address: str | None
    city_id: str = DEFAULT_CITY_ID

    @property
    def community_area_name(self) -> str:
        return _area_display_name(self.city_id, self.community_area_code)

    def to_dict(self) -> dict:
        # asdict() only serializes real dataclass fields, not @property
        # computed attributes -- community_area_name would silently drop
        # otherwise, breaking every consumer of to_dict() that expects it.
        return {**asdict(self), "community_area_name": self.community_area_name}

    @classmethod
    def from_dict(cls, data: dict) -> PermitRecord:
        """Rebuild a record from cached JSON, tolerating an older schema."""
        if not data.get("record_id") or not data.get("issue_date"):
            raise ValueError("cached permit record is missing record_id or issue_date")
        known = {f: data.get(f) for f in cls.__dataclass_fields__}
        known["work_description"] = known.get("work_description") or ""
        known["city_id"] = known.get("city_id") or DEFAULT_CITY_ID
        return cls(**known)


@dataclass
class Snapshot:
    """A cached slice of permit records plus the provenance to describe it."""

    records: list[PermitRecord]
    fetched_at: str
    date_range: tuple[str, str]
    #: Matches the producing source's `source_id`.
    source: str
    #: Plain-English provenance describing where these records came from.
    note: str = ""
    city_id: str = DEFAULT_CITY_ID

    def to_dict(self) -> dict:
        return {
            "fetched_at": self.fetched_at,
            "date_range": list(self.date_range),
            "source": self.source,
            "note": self.note,
            "city_id": self.city_id,
            "records": [r.to_dict() for r in self.records],
        }

    @classmethod
    def from_dict(cls, data: dict) -> Snapshot:
        rng = data.get("date_range") or ["", ""]
        return cls(
            records=[PermitRecord.from_dict(r) for r in data.get("records", [])],
            fetched_at=data.get("fetched_at", ""),
            date_range=(rng[0], rng[1]),
            source=data.get("source") or "unknown",
            note=data.get("note") or "",
            city_id=data.get("city_id") or DEFAULT_CITY_ID,
        )


class DataSource(ABC):
    """A place real building-permit records for one city can be read from."""

    source_id: str = "unknown"
    source_note: str = ""

    def __init__(self, city: CityConfig = CHICAGO) -> None:
        self.city = city

    @abstractmethod
    def fetch(
        self,
        window_days: int = DEFAULT_WINDOW_DAYS,
        limit: int = DEFAULT_LIMIT,
        progress: Callable[[int, int], None] | None = None,
    ) -> Snapshot:
        """Return up to `limit` records issued within the last `window_days`."""


# -- fixture source -----------------------------------------------------------


def _fixture_path_for(city_id: str) -> Path:
    return FIXTURE_PATH if city_id == "chicago" else FIXTURE_DIR / f"sample_permits_{city_id}.json"


class FixtureSource(DataSource):
    """Real permit records, pulled live and committed -- a demo, not a live feed.

    Every record in the fixture file is a genuine building permit pulled
    straight from the city's live Socrata endpoint on 2026-08-19 (see
    `_meta` in the file). It is real data about real permits. It is NOT a
    live query -- the set is fixed, so trend numbers built from it describe
    this fixed slice, not current permitting activity.
    """

    source_id = "fixture_sample"
    source_note = (
        "DEMO DATA -- not a live query. These {count} records are real {city} building "
        "permits, pulled from the live Socrata API on 2026-08-19 and committed to this "
        "repository as a fixture. They were picked for area and permit-type spread, not to "
        "represent current permitting activity. Live mode over the Socrata SODA API switches "
        "on with PERMITPULSE_LIVE=1."
    )

    def __init__(self, city: CityConfig = CHICAGO, path: Path | None = None) -> None:
        super().__init__(city)
        self.path = path or _fixture_path_for(city.city_id)

    def fetch(
        self,
        window_days: int = DEFAULT_WINDOW_DAYS,
        limit: int = DEFAULT_LIMIT,
        progress: Callable[[int, int], None] | None = None,
    ) -> Snapshot:
        """Load the fixture. `window_days` is ignored -- the set is fixed."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError) as exc:
            raise PermitDataError(f"Could not read the sample fixture at {self.path}: {exc}") from exc

        records = [PermitRecord.from_dict(r) for r in data.get("records", [])][:limit]
        if not records:
            raise PermitDataError(f"The sample fixture at {self.path} contains no records.")
        if progress:
            progress(len(records), len(records))

        days = sorted(r.issue_date for r in records)
        return Snapshot(
            records=records,
            fetched_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            date_range=(days[0], days[-1]),
            source=self.source_id,
            note=self.source_note.format(count=len(records), city=self.city.display_name),
            city_id=self.city.city_id,
        )


# -- live Socrata source -------------------------------------------------------


def _as_float(value) -> float | None:
    """Socrata returns numbers as strings; coerce, or None rather than crash."""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _display_address(row: dict) -> str | None:
    parts = [row.get("street_number"), row.get("street_direction"), row.get("street_name")]
    address = " ".join(p for p in parts if p)
    return address or None


def _to_record(row: dict) -> PermitRecord | None:
    """One Chicago Socrata JSON row -> a PermitRecord, or None if it lacks an identity/date."""
    record_id = row.get("id") or ""
    issue_date = (row.get("issue_date") or "")[:10]
    if not record_id or not issue_date:
        return None
    return PermitRecord(
        record_id=record_id,
        permit_number=row.get("permit_") or "",
        permit_status=row.get("permit_status") or "",
        permit_type=row.get("permit_type") or "",
        issue_date=issue_date,
        application_start_date=(row.get("application_start_date") or "")[:10] or None,
        processing_time_days=_as_float(row.get("processing_time")),
        work_type=row.get("work_type") or None,
        work_description=row.get("work_description") or "",
        reported_cost=_as_float(row.get("reported_cost")),
        community_area_code=row.get("community_area") or None,
        ward=row.get("ward") or None,
        latitude=_as_float(row.get("latitude")),
        longitude=_as_float(row.get("longitude")),
        address=_display_address(row),
        city_id="chicago",
    )


def _days_between(later: str | None, earlier: str | None) -> float | None:
    if not later or not earlier:
        return None
    try:
        delta = date.fromisoformat(later[:10]) - date.fromisoformat(earlier[:10])
    except ValueError:
        return None
    return float(delta.days) if delta.days >= 0 else None


def _to_record_nyc(row: dict) -> PermitRecord | None:
    """One NYC DOB NOW Socrata JSON row (dataset rbx6-tga4) -> a PermitRecord.

    Real field names confirmed against the live endpoint 2026-08-19. Migrated
    off the older ipu4-2q9a dataset (confirmed stale, no rows since
    2020-06-05). Unlike that dataset, this one has real free-text
    (job_description) and a real cost field (estimated_job_costs).
    `work_type` (e.g. "Sidewalk Shed") is this dataset's only categorical
    "kind of permit" field, so it fills both permit_type and work_type.
    """
    record_id = row.get("work_permit") or ""
    issue_date = (row.get("issued_date") or "")[:10]
    if not record_id or not issue_date:
        return None

    approved_date = (row.get("approved_date") or "")[:10] or None
    work_type = row.get("work_type") or None
    job_filing_number = row.get("job_filing_number") or ""

    house = (row.get("house_no") or "").strip()
    street = (row.get("street_name") or "").strip()
    address = " ".join(p for p in (house, street) if p) or None

    return PermitRecord(
        record_id=record_id,
        permit_number=job_filing_number or record_id,
        permit_status=row.get("permit_status") or "",
        permit_type=work_type or "",
        issue_date=issue_date,
        application_start_date=approved_date,
        processing_time_days=_days_between(issue_date, approved_date),
        work_type=work_type,
        work_description=row.get("job_description") or "",
        reported_cost=_as_float(row.get("estimated_job_costs")),
        community_area_code=row.get("nta") or None,
        ward=None,  # NYC permits aren't tracked by ward
        latitude=_as_float(row.get("latitude")),
        longitude=_as_float(row.get("longitude")),
        address=address,
        city_id="nyc",
    )


# Per-city: (row -> PermitRecord mapper, the Socrata date field to filter/sort on).
_CITY_ROW_MAPPERS: dict[str, tuple[Callable[[dict], PermitRecord | None], str]] = {
    "chicago": (_to_record, "issue_date"),
    "nyc": (_to_record_nyc, "issued_date"),
}


class SocrataSource(DataSource):
    """Live building-permit records from a city's Socrata SODA API.

    No auth is required for reasonable request volumes. Set `SOCRATA_APP_TOKEN`
    to raise the rate limit -- it is sent as the `X-App-Token` header, never
    hardcoded, never written to the snapshot cache.
    """

    source_id = "socrata_live"
    source_note = (
        "{count} building-permit records fetched live from {city}'s Socrata SODA API "
        "(dataset {dataset_id}, {domain}), covering permits issued in the last "
        "{window_days} days."
    )

    def __init__(
        self,
        city: CityConfig = CHICAGO,
        app_token: str | None = None,
        session: requests.Session | None = None,
    ) -> None:
        super().__init__(city)
        self.app_token = app_token or os.environ.get("SOCRATA_APP_TOKEN", "")
        self._session = session or requests.Session()
        try:
            self._to_record, self._date_field = _CITY_ROW_MAPPERS[city.city_id]
        except KeyError as exc:
            raise PermitDataError(f"No live row mapping is implemented for city '{city.city_id}'.") from exc

    def _headers(self) -> dict:
        headers = {"Accept": "application/json"}
        if self.app_token:
            headers["X-App-Token"] = self.app_token
        return headers

    def _fetch_page(self, where: str, limit: int, offset: int) -> list[dict]:
        params = {
            "$limit": limit,
            "$offset": offset,
            "$order": f"{self._date_field} DESC",
            "$where": where,
        }
        try:
            resp = self._session.get(
                self.city.socrata_url, params=params, headers=self._headers(), timeout=60
            )
        except requests.RequestException as exc:
            raise PermitDataError(f"Could not reach the Socrata API: {exc}") from exc
        if resp.status_code == 429:
            raise PermitDataError(
                "Socrata rate-limited this request (HTTP 429). Set SOCRATA_APP_TOKEN "
                "to raise the limit, or retry later."
            )
        try:
            resp.raise_for_status()
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise PermitDataError(f"Socrata response was unusable (HTTP {resp.status_code}): {exc}") from exc
        if not isinstance(body, list):
            raise PermitDataError(f"Socrata returned an unexpected response shape: {body!r}")
        return body

    def fetch(
        self,
        window_days: int = DEFAULT_WINDOW_DAYS,
        limit: int = DEFAULT_LIMIT,
        progress: Callable[[int, int], None] | None = None,
    ) -> Snapshot:
        if window_days < 1:
            raise ValueError("window_days must be at least 1")
        if limit < 1:
            raise ValueError("limit must be at least 1")

        start = date.today() - timedelta(days=window_days)
        where = f"{self._date_field} > '{start.isoformat()}T00:00:00'"

        records: list[PermitRecord] = []
        offset = 0
        while len(records) < limit:
            page_limit = min(_PAGE_SIZE, limit - len(records))
            rows = self._fetch_page(where, page_limit, offset)
            if not rows:
                break
            for row in rows:
                record = self._to_record(row)
                if record is not None:
                    records.append(record)
            if progress:
                progress(min(len(records), limit), limit)
            offset += len(rows)
            if len(rows) < page_limit:
                break  # short page means we've reached the end of the window
        records = records[:limit]  # a page that ignores $limit must not blow past the cap

        if not records:
            raise PermitDataError(
                f"Socrata returned no permits issued after {start.isoformat()}. Try a longer --window."
            )

        days = sorted(r.issue_date for r in records)
        return Snapshot(
            records=records,
            fetched_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            date_range=(days[0], days[-1]),
            source=self.source_id,
            note=self.source_note.format(
                count=len(records),
                city=self.city.display_name,
                dataset_id=self.city.dataset_id,
                domain=self.city.socrata_domain,
                window_days=window_days,
            ),
            city_id=self.city.city_id,
        )


# -- source selection -----------------------------------------------------


def get_source(city_id: str = DEFAULT_CITY_ID) -> DataSource:
    """The active data source for `city_id`: live Socrata if PERMITPULSE_LIVE=1, else the fixture.

    Unlike PatentPulse's EPO source there is no credential to key off of, so
    this API needs an explicit opt-in rather than an absence-of-key check.
    """
    city = CITIES.get(city_id)
    if city is None:
        raise PermitDataError(
            f"Unknown city '{city_id}'. Registered cities: {', '.join(sorted(CITIES))}."
        )
    if not city.has_dataset:
        raise PermitDataError(
            f"{city.display_name} has no permit dataset to fetch -- it does not publish a "
            "queryable permit-record open-data source. Only facts/process info is available "
            "for this city (via the advisor), not permit browsing or rollups."
        )
    return SocrataSource(city) if os.environ.get("PERMITPULSE_LIVE") == "1" else FixtureSource(city)


# -- snapshot cache --------------------------------------------------------


def snapshot_path(city_id: str = DEFAULT_CITY_ID) -> Path:
    return CACHE_DIR / f"snapshot_{city_id}.json"


# Kept as the pre-multi-city default path, still used as load_snapshot's/
# save_snapshot's default `path` argument.
SNAPSHOT_PATH = snapshot_path(DEFAULT_CITY_ID)


def default_city_id() -> str:
    """The city to assume when a request doesn't name one.

    The most recently cached city, or "chicago" if nothing's cached yet or
    the cache holds no recognized city -- never a guess dressed up as one.
    """
    if not CACHE_DIR.is_dir():
        return DEFAULT_CITY_ID
    candidates = sorted(CACHE_DIR.glob("snapshot_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        city_id = path.stem.removeprefix("snapshot_")
        if city_id in CITIES:
            return city_id
    return DEFAULT_CITY_ID


def load_snapshot(path: Path = SNAPSHOT_PATH) -> Snapshot | None:
    """Read the cached snapshot. None means "not fetched yet" -- and only that."""
    if not path.is_file():
        return None
    try:
        return Snapshot.from_dict(json.loads(path.read_text()))
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        raise PermitDataError(
            f"The snapshot at {path} is unreadable ({exc}). Delete it and run "
            "`permitpulse fetch` to rebuild."
        ) from exc


def save_snapshot(snapshot: Snapshot, path: Path = SNAPSHOT_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot.to_dict(), indent=1))
    return path
