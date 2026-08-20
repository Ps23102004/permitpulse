# PermitPulse

Construction-activity trends by Chicago neighborhood, built from the city's
real building-permit open data.

> **⚠️ Shipped state: demo data.** Out of the box PermitPulse computes rollups
> from a committed fixture of **48 real Chicago building permits** -- genuine
> records pulled live from the city's Socrata API, but a fixed snapshot, not a
> live query. Live mode over the real endpoint switches on the moment
> `PERMITPULSE_LIVE=1` is set. See [Going live](#going-live). Every payload
> says which mode produced it, in `scope.source` and in plain English in
> `scope.note`.

## What it actually does

```
Chicago building permits ──▶ snapshot ──▶ rollups: counts / cost / type / trend by area
```

Every number in the output is computed from real permit records. If the data
source is unavailable, PermitPulse fails loudly instead of inventing results.

## Setup

Requires Python 3.10+.

```bash
pip install -e .
```

## Usage

```bash
# Build the snapshot (fixture data by default)
permitpulse fetch

# Print rollups from the cached snapshot
permitpulse rollups
permitpulse rollups --json

# Local web app + JSON endpoint
permitpulse serve            # http://127.0.0.1:8471/api/rollups
```

`serve` only reads an existing snapshot -- run `permitpulse fetch` first, or
the endpoint returns 503 saying so. It never starts a network fetch inside an
HTTP request.

The snapshot is cached at `~/.permitpulse/snapshot.json` and reused until you
run `fetch` again. It also records which source built it.

## Going live

The fixture exists so the tool works today. Switching to a real, current
query is one environment variable -- the Socrata SODA API needs no
credentials at all for reasonable request volumes.

```bash
export PERMITPULSE_LIVE=1
permitpulse fetch --window 365 --limit 1000
```

`scope.source` flips from `fixture_sample` to `socrata_live`, and
`scope.note` changes with it. Nothing else in the codebase changes.

Optionally set `SOCRATA_APP_TOKEN` (free, from
<https://data.cityofchicago.org/profile/edit/developer_settings>) to raise the
rate limit -- it's sent as an `X-App-Token` header, never hardcoded, never
written to the snapshot cache.

## Data source

**Dataset:** Chicago Building Permits, Socrata dataset id `ydr8-5enu`.
**Endpoint:** `https://data.cityofchicago.org/resource/ydr8-5enu.json` --
Socrata's SODA API, JSON responses, `$limit`/`$offset`/`$where`/`$order`
query params, no auth required.

`community_area` in the raw data is a numeric code ("71", "25", ...), not a
name. `permitpulse/sources.py` ships the standard 77-entry Chicago community
area code -> name lookup (`CHICAGO_COMMUNITY_AREAS`) so rollups can report
"Auburn Gresham" instead of "71".

### `FixtureSource` -- the demo that ships today

48 real permits in `permitpulse/fixtures/sample_permits.json`, pulled live
from the endpoint above on 2026-08-19: six permits from each of February
through July 2026 (one `$where issue_date` range query per month) plus a
diverse batch of the most recent August issues, spanning 33 community areas,
4 permit types, and 2 statuses. Every field is real; nothing is generated.

### `SocrataSource` -- the real one

Pages through `$limit`/`$offset` against a `$where=issue_date > '...'` window,
same "fails loudly, never invents data" philosophy as the fixture: HTTP
errors and rate limits raise `PermitDataError` with the actual cause, never a
silent fallback to fake data.

## JSON contract (`GET /api/rollups`, `permitpulse rollups --json`)

```json
{
  "scope": {
    "source": "fixture_sample",
    "snapshot_date_range": ["YYYY-MM-DD", "YYYY-MM-DD"],
    "note": "string",
    "fetched_at": "ISO8601",
    "permit_count": 0
  },
  "by_area": [
    {"community_area_code": "71", "community_area_name": "Auburn Gresham", "permit_count": 0, "top_permit_type": "string"}
  ],
  "cost_summary": {
    "total_reported_cost": 0.0,
    "median_reported_cost": 0.0,
    "permits_with_cost": 0,
    "permits_without_cost": 0
  },
  "by_permit_type": [{"permit_type": "string", "permit_count": 0}],
  "monthly_trend": [{"month": "YYYY-MM", "permit_count": 0, "delta_from_prior_month": null}],
  "cost_by_area": [{"community_area_code": "71", "community_area_name": "Auburn Gresham", "total_reported_cost": 0.0, "median_reported_cost": 0.0, "permits_with_cost": 0}]
}
```

Records with no `reported_cost` are excluded from cost totals and medians
rather than counted as $0. `delta_from_prior_month` is `null` for the first
month in the series -- there is no prior month to compare against.

## Known limitations

- **The shipped default is 48 permits.** It shows what the pipeline produces,
  not current Chicago permitting activity.
- **Even live, it is a bounded window.** `fetch --window` caps how far back
  the query looks; a permit issued outside that window will not appear.
- **Rollups are simple aggregates**, not adjusted for population, building
  stock, or seasonality. A high permit count means more permits, not
  necessarily more construction value.

## Tests

```bash
pytest                    # everything, including one live network test
pytest -m "not network"   # skip the live-API test explicitly
```

`tests/test_sources_live.py` hits the real Socrata endpoint -- no credentials
needed, since the API is open. Everything else runs offline against the
committed fixture and mocked HTTP calls.

## License

MIT.
