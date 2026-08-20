"""Pure functions computing construction-activity rollups from a Snapshot.

No I/O, no network -- everything here operates on an in-memory list of
`PermitRecord`s and is unit-testable in isolation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import median

from permitpulse.cities import CHICAGO, CITIES, CityConfig
from permitpulse.sources import PermitRecord, Snapshot


def counts_by_area(records: list[PermitRecord]) -> list[dict]:
    """Permit counts per area, sorted by count descending.

    Records with no community_area_code are grouped under the "Unknown"
    bucket (code None) rather than dropped -- a missing area is a fact worth
    showing, not silently discarded. The display name comes from each
    record's own `community_area_name`, so this works for any city.
    """
    counts = Counter(r.community_area_code for r in records)
    names = {r.community_area_code: r.community_area_name for r in records}
    rows = [
        {
            "community_area_code": code,
            "community_area_name": names.get(code, "Unknown"),
            "permit_count": count,
        }
        for code, count in counts.items()
    ]
    rows.sort(key=lambda r: (-r["permit_count"], r["community_area_name"]))
    return rows


def cost_summary(records: list[PermitRecord], has_cost_field: bool = True) -> dict | None:
    """Total and median reported_cost, over records that report a cost.

    Records with no reported_cost are excluded from both the total and the
    median rather than treated as zero -- a missing cost is not a $0 permit.
    Returns None for a city whose dataset has no cost field at all (NYC) --
    that's a different fact from "cost happened to be $0" and must not be
    shown as one.
    """
    if not has_cost_field:
        return None
    costs = [r.reported_cost for r in records if r.reported_cost is not None]
    return {
        "total_reported_cost": sum(costs) if costs else 0.0,
        "median_reported_cost": median(costs) if costs else 0.0,
        "permits_with_cost": len(costs),
        "permits_without_cost": len(records) - len(costs),
    }


def breakdown_by_type(records: list[PermitRecord]) -> list[dict]:
    """Permit counts per permit_type, sorted by count descending."""
    counts = Counter(r.permit_type or "Unknown" for r in records)
    rows = [{"permit_type": ptype, "permit_count": count} for ptype, count in counts.items()]
    rows.sort(key=lambda r: (-r["permit_count"], r["permit_type"]))
    return rows


def _month_key(issue_date: str) -> str | None:
    """`YYYY-MM-DD` -> `YYYY-MM`, or None for an unparseable/blank date."""
    return issue_date[:7] if issue_date and len(issue_date) >= 7 else None


def monthly_counts(records: list[PermitRecord]) -> list[dict]:
    """Permit counts bucketed by issue month, sorted chronologically."""
    counts: Counter[str] = Counter()
    for r in records:
        month = _month_key(r.issue_date)
        if month:
            counts[month] += 1
    return [{"month": month, "permit_count": counts[month]} for month in sorted(counts)]


def month_over_month(records: list[PermitRecord]) -> list[dict]:
    """Month-over-month permit-count deltas, chronological.

    The first month in the series has no prior month to compare against, so
    its delta is reported as None rather than a misleading 0 or the raw count.
    """
    months = monthly_counts(records)
    trend = []
    previous: int | None = None
    for row in months:
        count = row["permit_count"]
        delta = None if previous is None else count - previous
        trend.append({"month": row["month"], "permit_count": count, "delta_from_prior_month": delta})
        previous = count
    return trend


def area_cost_totals(records: list[PermitRecord], has_cost_field: bool = True) -> list[dict] | None:
    """Total and median reported_cost per area, sorted by total cost descending.

    None for a city with no cost field at all (NYC) -- same reasoning as
    `cost_summary`.
    """
    if not has_cost_field:
        return None
    by_area: dict[str | None, list[float]] = defaultdict(list)
    names: dict[str | None, str] = {}
    for r in records:
        names.setdefault(r.community_area_code, r.community_area_name)
        if r.reported_cost is not None:
            by_area[r.community_area_code].append(r.reported_cost)
    rows = [
        {
            "community_area_code": code,
            "community_area_name": names.get(code, "Unknown"),
            "total_reported_cost": sum(costs),
            "median_reported_cost": median(costs),
            "permits_with_cost": len(costs),
        }
        for code, costs in by_area.items()
    ]
    rows.sort(key=lambda r: -r["total_reported_cost"])
    return rows


def top_permit_type_by_area(records: list[PermitRecord]) -> dict[str | None, str]:
    """The single most common permit_type per area code."""
    by_area: dict[str | None, Counter] = defaultdict(Counter)
    for r in records:
        by_area[r.community_area_code][r.permit_type or "Unknown"] += 1
    return {code: counter.most_common(1)[0][0] for code, counter in by_area.items()}


def no_dataset_scope(city: CityConfig) -> dict:
    """The payload for a facts-only city with no queryable permit dataset.

    Not fake empty data pretending to be real -- `scope.has_dataset` is False
    and there's no `by_area`/`cost_summary`/etc at all, so a caller can't
    mistake this for "zero permits found this year".
    """
    return {
        "scope": {
            "city": city.city_id,
            "city_display_name": city.display_name,
            "has_dataset": False,
            "note": (
                f"{city.display_name} does not publish a queryable permit-record dataset -- "
                "permit browsing, matching, and rollups aren't available for this city. The "
                "advisor can still answer using verified facts/process information."
            ),
            "official_resources": [list(pair) for pair in city.official_resources],
        }
    }


def build_rollups(snapshot: Snapshot) -> dict:
    """The full rollup payload the server and CLI both use."""
    records = snapshot.records
    city = CITIES.get(snapshot.city_id, CHICAGO)

    top_type_by_area = top_permit_type_by_area(records)
    by_area = counts_by_area(records)
    for row in by_area:
        row["top_permit_type"] = top_type_by_area.get(row["community_area_code"], "Unknown")

    start, end = snapshot.date_range
    return {
        "scope": {
            "city": city.city_id,
            "city_display_name": city.display_name,
            "source": snapshot.source,
            "snapshot_date_range": [start, end],
            "note": snapshot.note,
            "fetched_at": snapshot.fetched_at,
            "permit_count": len(records),
            "has_cost_field": city.has_cost_field,
            "official_resources": [list(pair) for pair in city.official_resources],
        },
        "by_area": by_area,
        "cost_summary": cost_summary(records, city.has_cost_field),
        "by_permit_type": breakdown_by_type(records),
        "monthly_trend": month_over_month(records),
        "cost_by_area": area_cost_totals(records, city.has_cost_field),
    }
