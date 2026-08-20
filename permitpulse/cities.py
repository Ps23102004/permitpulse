"""Per-city configuration registry.

PermitPulse covers exactly the cities listed in `CITIES` below -- each one
individually pulled from its city's real open-data endpoint and its DOB/permit
facts individually verified from official sources. Adding a city means adding
one `CityConfig` here with its own verified facts and a real fixture, never
assuming coverage the way a "nationwide" claim would.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityConfig:
    city_id: str
    display_name: str
    #: None for a facts-only city with no queryable permit dataset (has_dataset=False).
    socrata_domain: str | None
    dataset_id: str | None
    #: Zip prefixes used as a cheap "does this address belong here" check --
    #: not a geocoder, can false-positive/negative at the edges.
    zip_prefixes: tuple[str, ...]
    has_cost_field: bool
    cost_field: str | None
    #: The raw source field holding neighborhood/area info for this city.
    #: None for a facts-only city with no dataset.
    area_field: str | None
    #: code -> readable name, for cities whose area field is a code (Chicago).
    #: None when the raw field is already a readable name (NYC's nta).
    area_lookup: dict[str, str] | None
    #: Verbatim verified facts block used in the advisor's system prompt.
    facts: str
    official_resources: list[tuple[str, str]]
    #: False for a city with no queryable permit-record dataset at all (e.g.
    #: Greenwood, IN) -- facts/advisor still work, but nothing ever tries to
    #: fetch, cache, or roll up permit records for it. Defaults True so
    #: existing cities need no changes.
    has_dataset: bool = True

    @property
    def socrata_url(self) -> str:
        return f"https://{self.socrata_domain}/resource/{self.dataset_id}.json"


# -- Chicago's 77 standard numbered community areas -------------------------

CHICAGO_COMMUNITY_AREAS: dict[str, str] = {
    "1": "Rogers Park",
    "2": "West Ridge",
    "3": "Uptown",
    "4": "Lincoln Square",
    "5": "North Center",
    "6": "Lake View",
    "7": "Lincoln Park",
    "8": "Near North Side",
    "9": "Edison Park",
    "10": "Norwood Park",
    "11": "Jefferson Park",
    "12": "Forest Glen",
    "13": "North Park",
    "14": "Albany Park",
    "15": "Portage Park",
    "16": "Irving Park",
    "17": "Dunning",
    "18": "Montclare",
    "19": "Belmont Cragin",
    "20": "Hermosa",
    "21": "Avondale",
    "22": "Logan Square",
    "23": "Humboldt Park",
    "24": "West Town",
    "25": "Austin",
    "26": "West Garfield Park",
    "27": "East Garfield Park",
    "28": "Near West Side",
    "29": "North Lawndale",
    "30": "South Lawndale",
    "31": "Lower West Side",
    "32": "Loop",
    "33": "Near South Side",
    "34": "Armour Square",
    "35": "Douglas",
    "36": "Oakland",
    "37": "Fuller Park",
    "38": "Grand Boulevard",
    "39": "Kenwood",
    "40": "Washington Park",
    "41": "Hyde Park",
    "42": "Woodlawn",
    "43": "South Shore",
    "44": "Chatham",
    "45": "Avalon Park",
    "46": "South Chicago",
    "47": "Burnside",
    "48": "Calumet Heights",
    "49": "Roseland",
    "50": "Pullman",
    "51": "South Deering",
    "52": "East Side",
    "53": "West Pullman",
    "54": "Riverdale",
    "55": "Hegewisch",
    "56": "Garfield Ridge",
    "57": "Archer Heights",
    "58": "Brighton Park",
    "59": "McKinley Park",
    "60": "Bridgeport",
    "61": "New City",
    "62": "West Elsdon",
    "63": "Gage Park",
    "64": "Clearing",
    "65": "West Lawn",
    "66": "Chicago Lawn",
    "67": "West Englewood",
    "68": "Englewood",
    "69": "Greater Grand Crossing",
    "70": "Ashburn",
    "71": "Auburn Gresham",
    "72": "Beverly",
    "73": "Washington Heights",
    "74": "Mount Greenwood",
    "75": "Morgan Park",
    "76": "O'Hare",
    "77": "Edgewater",
}

# Verified 2026-08-19 via multiple independent live sources including
# chicago.gov itself. Do not add facts beyond this block -- no invented
# phone numbers, emails, addresses, or URLs.
CHICAGO_DOB_FACTS = """\
Chicago Department of Buildings — Main Office
121 N. LaSalle St., Room 900, Chicago, IL 60602
Phone: 312.744.3449
General questions email: dob-info@cityofchicago.org
For non-emergency city services / to report a building issue: dial 311 (or 311.chicago.gov)

Permit application: the Express Permit Program (launched November 6, 2023) is the CURRENT \
web-enabled platform to apply for building permits, check status, pay fees, and view \
inspections online. It replaced the older paper-based Easy Permit Program, which is retired \
and no longer a separate option.
- Apply online: https://ipi.cityofchicago.org/Permits
- Program info: https://www.chicago.gov/city/en/depts/bldgs/provdrs/permits/svcs/express-permits.html

Standard process: submit a complete application (with required plans/documents depending on \
scope), the city verifies documents and does technical plan review, then issues the permit \
once approved and fees are paid. Review time varies widely by project scope and complexity -- \
do not state a specific number of days as a guarantee, only that it varies by project type.

To find a licensed contractor: the City of Chicago publishes an official public lookup of \
currently licensed trade contractors (general, electrical, plumbing, and others) at \
https://webapps1.chicago.gov/licensedcontractors/ -- this is the only contractor-related \
resource to point users to. Never name or recommend a specific contractor/company, since none \
is verified -- always direct the user to this official lookup instead.
"""

CHICAGO = CityConfig(
    city_id="chicago",
    display_name="Chicago",
    socrata_domain="data.cityofchicago.org",
    dataset_id="ydr8-5enu",
    zip_prefixes=("606",),
    has_cost_field=True,
    cost_field="reported_cost",
    area_field="community_area",
    area_lookup=CHICAGO_COMMUNITY_AREAS,
    facts=CHICAGO_DOB_FACTS,
    official_resources=[
        ("Apply for a permit (Express Permit Program)", "https://ipi.cityofchicago.org/Permits"),
        (
            "Express Permit Program info",
            "https://www.chicago.gov/city/en/depts/bldgs/provdrs/permits/svcs/express-permits.html",
        ),
        ("Find a licensed contractor (official lookup)", "https://webapps1.chicago.gov/licensedcontractors/"),
    ],
)

# Verified 2026-08-19 via multiple corroborating live sources including
# nyc.gov itself. Do not add facts beyond this block.
NYC_DOB_FACTS = """\
New York City Department of Buildings (DOB)
Main phone: (212) 566-5000
DOB NOW Online Help: (212) 393-2544, email: ainfo@buildings.nyc.gov
For general city help: dial 311 (or 212-639-9675 from outside NYC)

Permit application: DOB NOW is the current online system for filing permit applications, \
paying fees, and tracking job/permit status.
- Public portal: https://a810-dobnow.nyc.gov/publish/Index.html
- Program info: https://www.nyc.gov/site/buildings/industry/dob-now-build.page

Standard process: submit a complete application (with required plans/documents depending on \
scope), DOB reviews and issues the permit once approved and fees are paid. Review time varies \
widely by project scope and complexity -- do not state a specific number of days as a \
guarantee.

To check a contractor's license/registration status, use the official public lookup: \
https://www.nyc.gov/site/buildings/industry/check-license-registration-status.page \
Never name or recommend a specific contractor/company -- always direct the user to this \
official lookup instead.
"""

NYC = CityConfig(
    city_id="nyc",
    display_name="New York City",
    socrata_domain="data.cityofnewyork.us",
    # DOB NOW: Build - Approved Permits -- migrated 2026-08-19 off the older
    # ipu4-2q9a ("DOB Permit Issuance") dataset, which was confirmed stale
    # (no new rows since 2020-06-05); this dataset was confirmed live through
    # 2026-08-18 and carries real cost data ipu4-2q9a never had.
    dataset_id="rbx6-tga4",
    # NYC zips aren't one clean prefix like Chicago's 606xx -- they span these
    # ranges (Manhattan/Bronx 100xx-104xx, Brooklyn 112xx, Queens 113xx-114xx,
    # Staten Island 103xx). A reasonable real approximation, not a geocoder --
    # same known-limitation caveat as Chicago's "606" check.
    zip_prefixes=("100", "101", "102", "103", "104", "112", "113", "114"),
    has_cost_field=True,
    cost_field="estimated_job_costs",
    area_field="nta",
    area_lookup=None,
    facts=NYC_DOB_FACTS,
    official_resources=[
        ("Apply for a permit (DOB NOW)", "https://a810-dobnow.nyc.gov/publish/Index.html"),
        ("DOB NOW program info", "https://www.nyc.gov/site/buildings/industry/dob-now-build.page"),
        (
            "Check a contractor's license (official lookup)",
            "https://www.nyc.gov/site/buildings/industry/check-license-registration-status.page",
        ),
    ],
)

# Verified 2026-08-19 directly from greenwood.in.gov. Neither Greenwood nor
# Johnson County, IN publishes a queryable individual-permit-record dataset
# (checked Johnson County's own open-data portal directly -- 40 datasets, all
# GIS/zoning/flood-map layers, none permit-level), so this city is
# facts-only: no dataset, no permit browsing/matching/rollups. Do not add
# facts beyond this block -- no invented phone numbers, emails, or URLs.
GREENWOOD_IN_FACTS = """\
City of Greenwood, Indiana — Building Commissioner
300 S. Madison Ave., Greenwood, IN 46142
Phone: 317.887.5230
Building Commissioner: Kenneth Seal, sealk@greenwood.in.gov

NOTE: Greenwood and Johnson County, Indiana do not publish a public, queryable database of \
individual building permits (verified against Johnson County's own open-data portal, which \
covers only GIS/zoning/infrastructure layers, no permit records). This tool cannot show past \
permit examples or cost trends for this area -- only the process/contact information below.

Some specific rules confirmed directly from the City of Greenwood's own building department \
page (as of 2026-08-19 -- verify current before relying on this for an actual project, city \
rules can change):
- Decks, pergolas, gazebos: any structure bigger than 3 feet by 3 feet requires a permit, \
regardless of whether it's attached to the house.
- Sheds/barns: a permit is required for any shed or barn, regardless of foundation type.
- Fences: no permit needed to install one, but height/easement rules apply under the City's \
Unified Development Ordinance.
- HVAC: "like for like" replacement doesn't need a permit; new equipment needing new electrical \
work, or ductwork changes, does need one.
- Window replacement: same-size replacement doesn't need a permit; a size change does.
- Roofing: a permit is required only if 25% or more of the decking is being removed/replaced.
- Concrete pad/patio: no permit required, but work in an easement or right-of-way needs \
separate approval.

Apply: contact the Building Commissioner's office directly (phone/email above) -- there is no \
self-service online portal confirmed for this city, unlike Chicago/NYC.
"""

GREENWOOD_IN = CityConfig(
    city_id="greenwood_in",
    display_name="Greenwood, IN",
    socrata_domain=None,
    dataset_id=None,
    zip_prefixes=("46142", "46143"),
    has_cost_field=False,
    cost_field=None,
    area_field=None,
    area_lookup=None,
    facts=GREENWOOD_IN_FACTS,
    official_resources=[
        ("Contact the Building Commissioner", "mailto:sealk@greenwood.in.gov"),
    ],
    has_dataset=False,
)

CITIES: dict[str, CityConfig] = {
    CHICAGO.city_id: CHICAGO,
    NYC.city_id: NYC,
    GREENWOOD_IN.city_id: GREENWOOD_IN,
}
DEFAULT_CITY_ID = CHICAGO.city_id


def all_zip_prefixes() -> tuple[str, ...]:
    prefixes: list[str] = []
    for city in CITIES.values():
        prefixes.extend(city.zip_prefixes)
    return tuple(prefixes)


def match_city_by_zip(zip_code: str) -> CityConfig | None:
    """The registered city whose zip_prefixes cover `zip_code`, or None."""
    for city in CITIES.values():
        if any(zip_code.startswith(prefix) for prefix in city.zip_prefixes):
            return city
    return None
