"""Permit advisor -- grounds an LLM answer in real matched permit records.

`find_similar_permits` does simple keyword-overlap matching against the
cached snapshot -- no embeddings, no fuzzy matching, this is a small enough
dataset that it doesn't need anything fancier. `find_permits_near_address`
tries a stricter, more honest match first: a street name extracted from the
question against `record.address`. `check_address_scope` catches the case
that matters most for honesty -- a zip code in the question that isn't
within the ACTIVE city's coverage -- so `ask_advisor` never silently gives
generic advice for an address the loaded snapshot has no data for; when the
zip actually belongs to one of PermitPulse's OTHER registered cities, the
warning names it, since that's a more useful answer than a flat "no". The
active city is whichever city produced the loaded `Snapshot` -- `ask_advisor`
pulls its facts, resources, and cost-field behavior from that city's
`CityConfig`, never a hardcoded one. Same "fails loudly, never invents data"
philosophy as the rest of this codebase, applied to prompting instead of
I/O: `ask_advisor` lets `AIBackendError` propagate rather than swallowing it
into a fake answer.
"""

from __future__ import annotations

import re

from permitpulse.ai_backend import AIBackend
from permitpulse.cities import CHICAGO, CHICAGO_DOB_FACTS, CITIES, CityConfig, match_city_by_zip
from permitpulse.sources import PermitRecord, Snapshot

_SYSTEM_PROMPT_TEMPLATE = """\
You are a permit advisor for {city_name} building permits. Answer ONLY using the \
verified facts and matched real permit examples below. If you don't know \
something specific -- an exact fee amount, an exact review time for this \
person's specific case -- say so plainly rather than inventing a number. \
Never state any contact information other than what is given in the \
verified facts block below. When you mention the permit application system, \
the online application, or the contractor lookup, include the exact URL \
given in the verified facts rather than paraphrasing it away, so the \
reader can click through.
{scope_note}
MATCH MODE: {match_mode}

VERIFIED FACTS ABOUT {city_name}'S PERMITTING PROCESS:
{facts}

REAL MATCHED PERMIT EXAMPLES FROM THE CACHED SNAPSHOT (grounding evidence, not a guarantee \
of what this specific project needs -- if there are none, say the snapshot didn't have a match):
{matches}

Structure your answer as: {structure_note}
"""

_STRUCTURE_WITH_COST = (
    "likely permit type(s) based on the matched examples, what the data shows about typical "
    "cost/volume for similar work in the city, and concrete next steps using only the verified "
    "facts above."
)
_STRUCTURE_NO_COST = (
    "likely permit type(s) based on the matched examples, what the data shows about typical "
    "volume for similar work in the city (this dataset has no cost data -- say so plainly if "
    "the user asks about cost, never estimate one), and concrete next steps using only the "
    "verified facts above."
)
_STRUCTURE_NO_DATASET = (
    "whether a permit is likely required for this project, based ONLY on the verified rules "
    "above -- no permit database exists for this city, so there are no example permits or "
    "cost/volume data to reference; never invent, guess, or imply one -- and concrete next "
    "steps using only the verified facts above."
)

# A number, then 1-4 words, preferring a match that ends on a common street
# suffix over one that doesn't -- e.g. "6637 S Greenwood Ave for a deck"
# should capture "S Greenwood Ave", not run on into "for". Not sophisticated,
# doesn't need to be for a substring match against `record.address`.
_STREET_SUFFIX = r"(?:St|Ave|Blvd|Dr|Rd|Ct|Pl|Way)\b"
_STREET_RE = re.compile(
    rf"\b\d+\s+((?:[A-Za-z]+\s+){{0,3}}{_STREET_SUFFIX}|(?:[A-Za-z]+\s+){{0,3}}[A-Za-z]+)",
    re.IGNORECASE,
)

_ZIP_RE = re.compile(r"\b(\d{5})\b")


def extract_zip(text: str) -> str | None:
    """The first 5-digit zip code found in `text`, or None."""
    match = _ZIP_RE.search(text)
    return match.group(1) if match else None


def check_address_scope(question: str, city: CityConfig) -> str | None:
    """Flag a zip code in `question` that isn't within `city`'s coverage.

    Returns a warning string when a zip is found that doesn't belong to
    `city`. Returns None when there's no zip to judge by, or the zip found
    IS within `city` -- both are "don't block, nothing specific to flag"
    cases, not a green light to claim the address is covered.

    When the zip instead matches one of PermitPulse's OTHER registered
    cities, the warning names it -- more useful than a flat "not covered".
    """
    zip_code = extract_zip(question)
    if not zip_code:
        return None
    if any(zip_code.startswith(prefix) for prefix in city.zip_prefixes):
        return None

    better = match_city_by_zip(zip_code)
    if better is not None and better.city_id != city.city_id:
        return (
            f"The address you mentioned (zip {zip_code}) looks like it's in {better.display_name}, "
            f"not {city.display_name} -- this session has {city.display_name} data loaded. Ask "
            f"again with ?city={better.city_id} for a location-specific answer; otherwise here's "
            f"how {city.display_name}'s process generally works, as a general reference only."
        )
    return (
        f"The address you mentioned (zip {zip_code}) doesn't look like it's in {city.display_name} "
        f"-- this tool only has permit data for {city.display_name} in this session. If you meant "
        f"a {city.display_name} address, try again with that; otherwise I can't give you anything "
        f"specific for this location, only how {city.display_name}'s process generally works in "
        "case it's a useful reference."
    )


def find_permits_near_address(snapshot: Snapshot, question: str, limit: int = 5) -> list[PermitRecord]:
    """Records whose `address` contains a street name extracted from `question`.

    Case-insensitive substring match against the real `address` field --
    stricter and more honest than keyword overlap, since it ties the answer
    to the literal street asked about instead of just similar project types.
    Returns [] when no street name can be extracted, or nothing matches --
    the caller falls back to `find_similar_permits` in that case.
    """
    match = _STREET_RE.search(question)
    if not match:
        return []
    street = match.group(1).strip().lower()
    matches = [r for r in snapshot.records if r.address and street in r.address.lower()]
    return matches[:limit]


def _tokens(text: str | None) -> set[str]:
    return set((text or "").lower().split())


def find_similar_permits(snapshot: Snapshot, query: str, limit: int = 5) -> list[PermitRecord]:
    """Records whose work_type/work_description/permit_type share words with `query`.

    Lowercase, whitespace-split, count overlapping words -- ranked by overlap
    count, ties broken by original snapshot order.
    """
    query_words = _tokens(query)
    if not query_words:
        return []
    scored = []
    for record in snapshot.records:
        record_words = (
            _tokens(record.work_type) | _tokens(record.work_description) | _tokens(record.permit_type)
        )
        overlap = len(query_words & record_words)
        if overlap > 0:
            scored.append((overlap, record))
    scored.sort(key=lambda pair: -pair[0])
    return [record for _, record in scored[:limit]]


def _format_matches(matches: list[PermitRecord], has_cost_field: bool) -> str:
    if not matches:
        return "No matching permit records were found in the cached snapshot for this query."
    lines = []
    for r in matches:
        description = (r.work_description or r.work_type or "").strip()
        if has_cost_field:
            cost = f"${r.reported_cost:,.0f}" if r.reported_cost is not None else "cost not reported"
            cost_part = f", reported cost {cost}"
        else:
            cost_part = ""
        lines.append(
            f"- {r.community_area_name}: {r.permit_type} ({r.permit_status}){cost_part} -- \"{description}\""
        )
    return "\n".join(lines)


_NO_DATASET_MATCH_MODE = (
    "NO PERMIT DATABASE -- this city does not publish any queryable permit-record dataset at "
    "all, so there is nothing to match against. Do not claim, invent, or imply any specific "
    "example permit, past project, or dollar cost. Answer using ONLY the verified facts/rules "
    "block below."
)
_NO_DATASET_MATCHES_TEXT = (
    "N/A -- this city has no permit database. There are no example permits to show."
)


def ask_advisor(
    snapshot: Snapshot | None, question: str, backend: AIBackend, city: CityConfig | None = None
) -> dict:
    """Find grounding examples, ask the backend, return a structured answer.

    The active city is whichever city produced `snapshot` (`snapshot.city_id`)
    when a snapshot is given; for a facts-only city with no dataset
    (`CityConfig.has_dataset=False`) there is no snapshot to load at all, so
    the caller passes `city` explicitly instead and `snapshot` is None. In
    that case permit matching is skipped entirely -- no `find_similar_permits`
    or `find_permits_near_address` call, since there's no snapshot to search
    -- and the system prompt tells the model plainly there's no permit
    database, so it must answer from the verified facts/rules alone.

    Checks `question` for an out-of-scope zip code first. When found, the AI
    call still runs -- framed via the system prompt as general reference
    only, nothing claimed as specific to that address -- but the returned
    `answer` leads with the scope warning, unmistakably, before anything the
    model says.

    When a snapshot IS available, prefers a real street-address match
    (`find_permits_near_address`) over generic keyword matching when a street
    name can be extracted from the question and it hits at least one record;
    otherwise falls back to `find_similar_permits`. Either way the system
    prompt states which mode produced the matches, so the model doesn't blur
    "permits at your literal street" with "permits similar in type elsewhere
    in the city".

    Raises `AIBackendError` on backend failure -- the caller (the server)
    turns that into an HTTP error response rather than this swallowing it.
    """
    if snapshot is not None:
        city = CITIES.get(snapshot.city_id, CHICAGO)
    if city is None:
        raise ValueError("ask_advisor needs either a snapshot or an explicit city")

    scope_warning = check_address_scope(question, city)

    if snapshot is None:
        matches: list[PermitRecord] = []
        match_mode = _NO_DATASET_MATCH_MODE
        matches_text = _NO_DATASET_MATCHES_TEXT
        structure_note = _STRUCTURE_NO_DATASET
    else:
        address_matches = find_permits_near_address(snapshot, question)
        if address_matches:
            matches = address_matches
            match_mode = (
                "ADDRESS-SPECIFIC -- these are real permits at the literal street named in the "
                "question, not just similar project types elsewhere in the city. Say so."
            )
        else:
            matches = find_similar_permits(snapshot, question)
            match_mode = (
                "GENERAL KEYWORD MATCH -- no street address was recognized in the question (or "
                "none matched the snapshot), so these are permits similar in project type, not "
                "tied to any specific address from the question. Say so."
            )
        matches_text = _format_matches(matches, city.has_cost_field)
        structure_note = _STRUCTURE_WITH_COST if city.has_cost_field else _STRUCTURE_NO_COST

    scope_note = (
        f"\nOUT OF SCOPE: {scope_warning}\nThe user has already been told this. Do not claim "
        "anything below as specific to that address -- treat it as general reference "
        "information only.\n"
        if scope_warning
        else ""
    )

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(
        city_name=city.display_name,
        scope_note=scope_note,
        match_mode=match_mode,
        facts=city.facts,
        matches=matches_text,
        structure_note=structure_note,
    )
    answer = backend.complete(system_prompt, question)
    if scope_warning:
        answer = f"{scope_warning}\n\n{answer}"
    return {
        "answer": answer,
        "matched_permits": [m.to_dict() for m in matches],
        "model": backend.model,
        "city": city.city_id,
    }
