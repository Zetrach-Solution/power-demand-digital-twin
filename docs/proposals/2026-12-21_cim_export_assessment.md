# CIM export for utility planning tools: an assessment (design note)

Platform, 2026-12-21. For issue #1307 (parent: epic #1123). Concern `power_system_modelling` of `docs/architecture/model.yaml`, ring
`assess`, row "CIM/CGMES vocabulary" (decision 0059 point 4); decision 0081 point 9 puts a CIM (IEC 61968/61970) export in the radar's
Assess ring. This note answers three questions: which CIM profile a utility planning tool accepts, what PDDT can fill from public data, and
whether to adopt a pandapower or CGMES export now or defer it. It is an assessment: nothing is built, and no decision record changes.

**Recommendation: defer.** A planning tool accepts CIM as a network model, and PDDT has no network. What PDDT can fill is a set of
substations with loads on them, which a tool imports as unconnected nodes. The buyer gets the same content, more simply, from the member
station export. Reopen on one of the conditions under "When to reopen".

## Sources and their limits

This run had no web access. The standards and product behaviour below come from the agent's knowledge of the published standards and
vendor documentation up to 2026, **not re-read on the day**. Each claim is phrased at the level of confidence it deserves. Before anything
here is acted on, a reader confirms the product rows against the vendors' current documentation, and in particular the row for the tool the
buyer names.

## What CIM is, and which part a planning tool reads

The Common Information Model is one UML model published in three IEC series:

| Standard | Scope | What a planning study uses from it |
|---|---|---|
| IEC 61970-301 | the CIM base: equipment, topology, measurements (transmission and energy management) | the classes every profile draws on: `Substation`, `VoltageLevel`, `BaseVoltage`, `PowerTransformer`, `ACLineSegment`, `ConnectivityNode`, `Terminal`, `EnergyConsumer` |
| IEC 61968-11 | distribution extensions (assets, customers, unbalanced lines and phases) | the distribution network model, below the substation |
| IEC 61968-13 | the Common Distribution Power System Model (CDPSM): profiles for exchanging a distribution network | the distribution utilities' exchange profile |
| IEC 61970-452, -456, -552 and the 600 series | static network profiles, state profiles, the CIM RDF/XML serialisation (CIMXML), and CGMES | the transmission exchange |

**CGMES** (the Common Grid Model Exchange Standard) is ENTSO-E's profile set on that base, the form in which European transmission
operators exchange grid models; versions 2.4.15 and 3.0 are both in use, and ENTSO-E runs conformity tests for tools. A model is split into
profiles that are exchanged as separate files:

| Profile | Holds |
|---|---|
| Equipment (EQ) | equipment, its ratings and impedances, containment (`Substation` → `VoltageLevel` → `Bay`), connectivity nodes |
| Topology (TP) | which terminals meet at which topological node |
| Steady State Hypothesis (SSH) | the operating point of one snapshot: each load's P and Q, generator set points, tap positions, switch states |
| State Variables (SV) | the solved power flow of that snapshot |
| Geographical Location (GL) and Diagram Layout (DL) | coordinates and a one-line diagram |
| Boundary (EQBD, TPBD) | the shared boundary points between operators' models |

### What a planning tool accepts

| Tool | CIM it is documented to accept |
|---|---|
| DIgSILENT PowerFactory | CGMES 2.4.15 and 3.0, import and export, among the tools that took part in ENTSO-E's conformity testing |
| Siemens PSS®E and PSS®SINCAL | CGMES import and export, through Siemens's model management (PSS®ODMS) or the tools' own converters |
| GE Vernova's network model management (GridOS) | a CIM-based network model; CIMXML in and out |
| NEPLAN | CGMES import and export |
| Distribution planning tools (Eaton CYME, DNV Synergi Electric) | CIM interfaces for the distribution model, which utilities fill from their GIS; profiles vary by version and contract |
| Open source: PowSyBl (LF Energy), pandapower, OpenDSS | PowSyBl reads and writes CGMES 2.4.15 and 3.0 (`pypowsybl` in Python); pandapower reads CGMES into a pandapower network (`pandapower.converter.cim`) and has no CGMES writer among its documented converters; OpenDSS exports a distribution model in the CIM100 profile that PNNL's GridAPPS-D uses |

Two things follow for the question "which profile does a utility planning tool accept":

1. **At the transmission level the answer is CGMES**, EQ plus TP plus SSH as a minimum, because that is what conformity is tested on.
2. **At the distribution level there is no single answer.** A distribution utility's planning model comes from its own GIS, through a
   CDPSM-shaped or vendor-specific CIM interface, and the profile is whatever its tool and its GIS integrator agreed. No public statement
   was found of the profile a Japanese distribution utility's planning tool accepts. The buyer has to name it; this note cannot.

Every one of these imports expects a **network**: equipment joined by terminals and connectivity nodes, with ratings and impedances, so
that a power flow can be solved. A load in CIM is an `EnergyConsumer` hung on a connectivity node; its P and Q are set per snapshot in SSH.
A year of hourly values is not one CGMES model. It is one SSH file per hour against a single EQ, or a time series exchanged outside
CGMES.

## What PDDT can fill from public data

Each row names what a CGMES model needs, whether PDDT holds it, and where. Every source is the register or a served table of
`docs/DATA_CONTRACT.md` §1. Nothing new would be derived.

| CIM element (profile) | Needed for | PDDT holds it | Where |
|---|---|---|---|
| `GeographicalRegion`, `SubGeographicalRegion` (EQ) | containment | yes: the utility and its area | the register's utility |
| `Substation` with name and identifier (EQ) | containment, the join to the utility's own model | yes, keyed by the register key, **not** by the utility's own model identifier (mRID) | `pub.station` |
| `Location`, `PositionPoint` (GL) | maps | yes, for the register's stations | the station's label coordinates |
| `BaseVoltage`, `VoltageLevel` (EQ), primary side | containment, nominal voltage | yes | `primary_voltage` (`canonical.haihen_roster.pri_kv`, served as `pub.station.primary_kv`; the glossary's row for 一次電圧) |
| `VoltageLevel` (EQ), secondary side | the feeder side | only a nominal class, not per station | none: the register has no reliable secondary voltage (`docs/GLOSSARY.md`, 一次電圧) |
| `PowerTransformer`, `PowerTransformerEnd.ratedS` (EQ) | thermal limit | an aggregate only: operating capacity and equipment capacity per station, not per bank | `operating_capacity_mw`, `equipment_capacity_mw` (`docs/DATA_CONTRACT.md` §1) |
| `PowerTransformerEnd` r, x, tap changer (EQ, SSH) | power flow | **no**: not published | none |
| `ACLineSegment` with r, x, length; `ConnectivityNode`, `Terminal` (EQ, TP) | power flow, which station feeds which | **no**: Japan publishes no feeder topology and no distribution impedances (decision 0080 point 6; `docs/REJECTED.md`, "An AC power-flow engine") | none |
| `Switch` states (SSH) | the operating topology | **no** | none |
| `EnergyConsumer` P per hour (SSH) | load | yes: the hourly estimate of total demand and net flow | `pub.station_series` |
| PV as a generating unit (`PhotoVoltaicUnit` with `PowerElectronicsConnection` in CGMES 3.0), P per hour (SSH) | generation | yes: the hourly PV estimate | `pub.station_series` |
| Q (reactive power) per hour (SSH) | power flow | **no**: the estimate is active power only; any Q would be an assumed power factor | none |
| Provenance: estimate, not measurement | correct use | no CIM home: a CGMES load has no field that says "estimated, with this error" | the model card and `docs/ACCURACY.md`, outside the file |

**What an export would hold, then:** a substation list with coordinates, voltage and an aggregate rating, and an hourly P on a load and a
PV unit at each. There would be no connectivity, no impedances, no Q and no switching. In a planning tool that imports as substations that
are not joined to anything. A power flow cannot run on it, and it cannot be merged with the utility's own model without a mapping from our
register key to their mRIDs, which is not public.

The one part a utility's model could use is the hourly P per substation. In CIM terms that is an SSH-like load update keyed by the
utility's own identifiers. Without those identifiers it becomes a time series keyed by station name and position: what the member station
export (`docs/proposals/2026-11-08_member_station_export.md`) already delivers as a table, which every one of the tools above imports.

## Options

| Option | What it buys | What it costs | Verdict |
|---|---|---|---|
| A. CGMES export now, through PowSyBl (`pypowsybl`) | a file that opens in PowerFactory, PSS®E and NEPLAN | a model with no connectivity or impedances, which a conformity check flags and a planner cannot solve; a new dependency and a new export route for a data asset (CLAUDE.md: data assets do not leave the project before ESI phase 4 ends, but through the member routes) | no |
| B. pandapower network, then CGMES | the network tier of decision 0080 point 6 | pandapower has no CGMES writer, and there is no topology to build its network from; 0081 rejects pandapower "until a network topology exists" | no, for the same reason as 0081 |
| C. Load profiles only, as CIM time series or SSH per hour | the one part a utility's model could take | needs the utility's mRIDs to be useful; 8,760 SSH files per station set is a heavy way to ship a table | no, while no utility gives us its identifiers |
| D. **Defer**; keep the member station export as the channel; keep the radar row at `assess` | nothing new to run | nothing | **yes** |

## Recommendation

**Defer the CIM export.** Keep `power_system_modelling` at ring `assess` in `docs/architecture/model.yaml` and decision 0059. Product
positioning stays as 0081 point 9 states it: PDDT is an outside-in twin for buyers who have no access to a utility's network model, and it
complements the utilities' tools. A buyer who wants PDDT's estimate inside a planning tool takes the member station export, a table keyed by
station, and maps it onto the network model the buyer holds.

## When to reopen

Any one of these reopens the assessment, and the reopening issue names the condition:

1. **A named buyer names a tool and a profile.** A utility, or a member of the industry consortium, states in writing the CIM profile its
   planning tool imports and provides, or agrees to receive, the identifiers to key on. Then option C becomes useful. Its product is
   `pypowsybl`'s CGMES writer for SSH, or the buyer's stated profile, with PDDT's estimate as loads against the buyer's EQ.
2. **Network data become available** (decision 0080 point 6): feeder topology and line types for an area, from a utility or a public
   release. Then the network tier is built in pandapower as 0080 says, and its CGMES export goes through PowSyBl, since pandapower only
   reads CGMES.
3. **A regulator or OCCTO publishes a CIM-based exchange requirement** for distribution data that applies to a third party such as PDDT.

## What this note does not change

- No code, dependency, decision record or radar ring changes. `docs/REJECTED.md` keeps its AC power-flow entry as it stands.
- The note moves to `docs/proposals/archive/` when an issue reopens the assessment on one of the conditions above, or when the
  `power_system_modelling` row leaves `assess`.
