"""The scenario spec's input bounds and the per-run cost cap (decision 0081 point 6; OWASP API Security Top 10 2023, API4 unrestricted
resource consumption).

The one place the limits are declared. The pydantic models read them: `ScenarioSpec` and `BaseCaseRef` (`pddt_scenarios.spec`, which
re-exports every name here) and each modification type's model. So the API, the DAG's `plan` step and the JSON Schema a client validates
against all apply the same bounds, and no caller keeps a copy. They live in a module of their own because `spec` imports the installed
modification types when it is imported, so a modification type's module cannot import `spec`.

The station figure behind the cost cap is a generous round-up of the distribution register, never the published count (CLAUDE.md,
discipline 2); a test reads the register's count from `docs/key_numbers.json` and holds the values below to it.
"""

from __future__ import annotations

STATIONS_ROUNDED_UP = 10_000
"""The basis of the cost cap, not a bound of its own: the distribution register's stations (`stations.registry_daicho` in
`docs/key_numbers.json`) rounded up to the next power of ten, which leaves the register room to grow by half again before a national run of
one modification per station (the asynchronous national runs, the third serving tier of point 5) reaches the cap."""

RUN_COST_MAX = STATIONS_ROUNDED_UP**2
"""The per-run cost cap, in station-modifications: a spec's distinct stations times its modifications (`run_cost`, as point 6 defines it and
as the run row stores both numbers). A national run of one modification at every station of a register of `STATIONS_ROUNDED_UP` stations
is exactly at the cap; ten modifications at every station of today's register is over it."""

MODIFICATIONS_MAX = 2 * STATIONS_ROUNDED_UP
"""The most modifications one spec lists: one at every station of a grown register, or two at each of half of them. Past it the list alone
is too long to store in the run row or apply in one run; within it, the cost cap decides."""

TRANSFORMER_KVA_LARGEST = 30_000
"""The largest distribution transformer the size bound is a multiple of, in kVA: a 30 MVA bank, above the common ratings of a distribution
substation's 66/6.6 kV banks (10 to 20 MVA). Declared as an engineering figure for a bound, not read from the register and not a figure of
the result."""

SIZE_KW_MAX = 10 * TRANSFORMER_KVA_LARGEST
"""The largest size in kW of one modification (added PV, added load, the power of added storage): ten of the largest distribution
transformer, several whole substations' worth, so no physical addition at one station is refused, while a size whose flows have no physical
meaning (or overflow a KPI's sum over the year) is."""

STATION_ID_MAX = 64
"""The longest station identifier, in characters. The register's key is `<utility>/<station_id>` (`db/pub/station_roster_input.sql`, the
API's `/v1/stations/{key}` routes): a utility code of at most eight capitals and a register id of a few characters, so 64 leaves room."""

STATION_ID_PATTERN = r"^[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)?$"
"""The register's identifier character set: a register id (`substation_master.station_id`, the dbt model
`substation_load_substation_locations`: ASCII letters, digits and underscores, as `HL_673`, a utility's own code, or digits alone; the
hyphen of the run job's area-prefixed test ids), optionally after its utility code and a slash, as the register key the API's station
routes take. No space, no control character, nothing a log line or a path could be split on."""

MODEL_NAME_MAX = 128
"""The longest registered model name, in characters: half of the MLflow registry's own column (256), and far above the project's names
(`<engine>` and `<engine>-candidates`, `dt/registry/model_registry.py`)."""

MODEL_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
"""The registry's name pattern: letters, digits, dot, underscore and hyphen, starting with a letter or digit. A subset of the names MLflow
accepts (it refuses `/` and `:`), without `@`, which would split the base case's URI `models:/<model_name>@<alias>`."""

ALIAS_MAX = 64
"""The longest MLflow alias, in characters: well under MLflow's own limit (255) and far above `champion` and `challenger`."""

PARAMETERS_MAX = 32
"""The most parameters one spec carries: a run's knobs, not a data channel."""

PARAMETER_NAME_MAX = 64
"""The longest parameter name, in characters."""

PARAMETER_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_.-]*$"
"""A parameter name: an ASCII identifier, starting with a letter, with dots and hyphens allowed after it."""

PARAMETER_TEXT_MAX = 256
"""The longest string value of a parameter, in characters."""

PUBLISHED_WEATHER_YEAR = 2024
"""The weather year of every published build: FY2024, April 2024 to March 2025; `base_case.HOURS` is its hours, from the calendar. Here, not in
`spec`, for the reason above: `base_case` reads it, and `spec` imports `base_case` through the modification types. Another year is a later
modification type."""

SHAPE_HOURS_MAX = 24 * 366
"""The longest custom load profile (D2's `shape_kw`), storage operating schedule (D3's `schedule_kw`) or price curve (D3's
`price_yen_per_kwh`), in hours: a fiscal year that holds 29 February. Its exact length is the hours of the spec's weather year, which
`ScenarioSpec` checks; this bound stops a longer list before the model reads it."""

PRICE_YEN_PER_KWH_MAX = 1_000
"""The largest magnitude of one hour of a price curve (D3's `price_yen_per_kwh`), in yen per kWh, either sign. An engineering bound, not a
figure of the result: several times the dearest hour Japan's day-ahead market has cleared (a few hundred yen per kWh, in the January 2021
scarcity), so a developer's own stress curve is taken, while a curve written in yen per MWh by mistake, a thousand times its value, is
mostly refused, and no hour's revenue overflows a KPI's sum over the year. A negative price, paid to take energy, is allowed."""

CUSTOM_PROFILES_MAX = 8
"""The most added loads with a custom profile (`profile: "custom"`), stores with a storage operating schedule (`dispatch: "schedule"`) and
stores with a price curve of their own (`dispatch: "arbitrage"`) together, plus the run's one price curve (`ScenarioSpec.price_yen_per_kwh`,
counted once however many stores take it), each one value per hour of the year (about 200 kB of JSON at most), one spec carries:
a site screening's handful of candidate parts, while the spec stays within `SPEC_JSON_BYTES_MAX`."""

SPEC_JSON_BYTES_MAX = 8 * 1024 * 1024
"""The most bytes a valid spec's canonical JSON (`canonical_json`) takes, 8 MiB, what the bounds above imply.
The largest canonical form is `MODIFICATIONS_MAX` modifications at the longest station ids with the longest numbers, storage at about 225
bytes each (so about 4.5 MB), `CUSTOM_PROFILES_MAX` of them custom load profiles of `SHAPE_HOURS_MAX` such numbers (about 1.8 MB), plus the
longest parameters and base case; a test builds that spec and holds it under this limit.
The API also checks it on its own, as the byte bound of a submitted body read on the wire (dt/api/body.py): a body over it is refused from its
`Content-Length`, or at the first chunk past it, before the model reads anything."""
