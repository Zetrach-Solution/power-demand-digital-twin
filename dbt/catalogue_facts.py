"""Write the catalogue's source facts into dbt/models/sources.yml as `meta`, from dbt/catalogue_facts.yml.

    python dbt/catalogue_facts.py            # print the file it would produce (nothing is written)
    python dbt/catalogue_facts.py --check    # exit 1 if dbt/models/sources.yml or an exposure file is not what the register, the routes and the pages produce
    python dbt/catalogue_facts.py --write    # rewrite dbt/models/sources.yml, exposures.yml, page_exposures.yml and the docs/security pages

Each table dbt reads in sources.yml carries a marked block (a catalogue-only table, `catalogue_only`, carries none):

    # catalogue-facts:begin <schema.table>
    meta: ...
    # catalogue-facts:end

and only the lines between the markers are ever replaced. Reads files only; touches no database. For each table the block lists, from the
register, the public sources that table rests on, followed through `built_from` to the sources: their name, page, the year of the file we hold,
the terms page, the date the terms were read, and where consent stands.

dbt/models/exposures.yml has one marked block of the same kind, `api-routes`: the API's read-only routes as dbt exposures, from each route's own
`x-reads` (dbt/api_exposures.py). dbt/models/page_exposures.yml has one, `web-pages`: the web pages as dbt exposures, from the routes each page's
code calls.

dbt/models/catalogue_inputs.md ends with the doc block `source_inventory` (#1401): one line per public source, from the inventory rows that
`config.meta` of the source tables carry (`inventory`, `published_through`, `ingested_by`, `held`, `no_freshness`, `completeness`) and their
freshness blocks; a row's `completeness` names the source table whose `loaded_at_query` block checks it (#1397), and --check refuses one that has none.
Each row's `release` says how the release watcher finds the latest fiscal year (releases(); #1408): a pattern read on its page, or, for a page a
machine may not read, the loader's own test of its held files (`held`, with `utilities` for a test held per utility, one row each; #1764),
and --check refuses a row without one.

It ends with the doc block `personal_data_inventory` (#1780): one line per declared column whose `config.meta.personal_data` is a class other
than `none`, with the SQL constants of dt/api/store.py that insert or update it and its table's `retention` (#1802), then the members' identity
provider: the user-profile attributes and the event settings of its realm file (the register's `identity_provider`), and --check refuses an
attribute the register does not classify or one the realm lacks.

docs/security/retention_schedule.md has one marked block (#1974): the retention schedule, one row per store that holds a member's data, from
the tables' `retention` meta and the register's `retention_schedule`, with the realm's two periods read from the realm.
docs/security/log_inventory.md has one of the same kind (#2097): the log inventory, one row per log sink of the register's `log_inventory`.
docs/security/authorisation_matrix.md has one (#2111): the authorisation matrix, one row per route family of the register's `authorisation_matrix`.
docs/security/session_inventory.md has one (#2134): the session inventory, one row per session holder of the register's `session_inventory`, its
periods read from the realm and the modules' constants, its concurrent-session cell from the realm's authentication flows.
docs/security/crypto_inventory.md has one (#2144): the cryptographic inventory, one row per use of cryptography of the register's `crypto_inventory`,
each algorithm or setting read from the realm, the Caddyfile, compose.yaml or the module constants and calls it names.
docs/security/limit_inventory.md has one (#2193): the limits inventory, one row per limit of the register's `limit_inventory`, each value read from the
constant or the Caddyfile zone that enforces it, then the resource-demanding functions of its `resource_demanding` with their defences; --check refuses
a `_MAX` constant of limits.py or dt/api, or a rate-limit zone of the Caddyfile, that has not exactly one row (limit_problems).
"""
import argparse
import ast
import csv
import fnmatch
import json
import pathlib
import re
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
REGISTER = HERE / "catalogue_facts.yml"
SOURCES = HERE / "models" / "sources.yml"
DOCS = HERE / "models" / "catalogue_inputs.md"
GRANTS = HERE / "grants.yml"
BEGIN = re.compile(r"^(?P<indent> *)# catalogue-facts:begin (?P<table>\S+)\s*$")
END = re.compile(r"^ *# catalogue-facts:end\s*$")
FOUR = ("page", "year", "terms", "consent")

sys.path.insert(0, str(REPO / "orchestration"))
sys.path.insert(0, str(REPO))
import api_exposures  # noqa: E402  the API routes as dbt exposures, beside this file
import pgdt_loaders  # noqa: E402  FAMILIES: the source families the loader DAGs ingest, for the inventory's source names

from dt.publish import freshness_rows  # noqa: E402  the one reader of the catalogue's `published_through`, shared with the freshness check

FLOW_SOURCES = REPO / "data" / "flow_sources.yaml"      # its `collection` block records each utility's terms and the day they were read (load_published)


def load_published(declared=FLOW_SOURCES, catalogue=freshness_rows.CATALOGUE):
    """The record-level `checked` and one line per utility, each fact from its one record: the page from `config.meta.release.pages` and the
    published year (and its own `checked`, if it has one) from `config.meta.published_through` of the flow source in `catalogue`
    (dbt/models/sources.yml), and `terms` and `terms_read` (its date part) from `collection.<UTILITY>` of `declared` (data/flow_sources.yaml).
    A utility with a ruled condition, in `config.meta.release.conditions`, carries it as `condition`.
    A utility that one of the three lists and another does not is refused, and so is a condition for a utility with no year."""
    checked, years = freshness_rows.published_through(catalogue)        # strict: a missing or malformed year or date is refused there
    [flow] = [t for s in yaml.safe_load(pathlib.Path(catalogue).read_text(encoding="utf-8"))["sources"] if s["name"] == freshness_rows.FLOW_SOURCE[0]
              for t in s["tables"] if t["name"] == freshness_rows.FLOW_SOURCE[1]]
    release = flow["config"]["meta"].get("release") or {}
    pages, conditions = release.get("pages") or {}, release.get("conditions") or {}
    if set(conditions) - set(years) or not all(isinstance(v, str) and v for v in conditions.values()):
        raise ValueError(f"release.conditions of the flow source: every entry is a utility of published_through with a non-empty text: {conditions}")
    collection = yaml.safe_load(pathlib.Path(declared).read_text(encoding="utf-8")).get("collection") or {}
    for name, listed in (("release.pages of the flow source", pages), ("collection of data/flow_sources.yaml", collection)):
        if set(listed) != set(years):
            raise ValueError(f"the utilities of {name} and of the catalogue's published_through differ: "
                             f"{sorted(set(listed) ^ set(years))}; every utility has one entry in each")
    out = {}
    for u in years:
        c = collection[u] or {}
        if not (c.get("terms") and c.get("terms_read")):
            raise ValueError(f"{u}: data/flow_sources.yaml collection.{u} needs both `terms` and `terms_read`")
        out[u] = {"page": pages[u], **years[u], "terms": c["terms"], "terms_read": str(c["terms_read"])[:10]}
        if u in conditions:
            out[u]["condition"] = conditions[u]
    return checked, out


def load():
    """The register and the published facts: each utility's page and terms, from load_published()."""
    reg = yaml.safe_load(REGISTER.read_text(encoding="utf-8"))
    return reg, {"utilities": load_published()[1]}


def publisher_facts(reg, fresh, pid):
    """The facts of one publisher id as a dict with the four needed facts and the rest."""
    if pid in reg["publishers"]:
        p = reg["publishers"][pid]
        return {"publisher": p["name"], "source": p["source"], "page": p["page"], "year": p["year"],
                "terms": p["terms"], "terms_read": p["terms_read"], "consent": p["consent"]}
    raise KeyError(f"publisher {pid!r} is not in the register")


def utility_facts(reg, fresh, key):
    u = fresh["utilities"][key]
    return {"publisher": reg["utilities"][key], "source": reg["utility_list_source"], "page": u["page"],
            "year": reg["utility_list_years"][key]["year"], "terms": u["terms"], "terms_read": u["terms_read"], "consent": reg["utility_list_consent"]}


def flow_year(reg, key):
    """The year of one utility's flow files as the catalogue states it: the register's own words (`utility_flow_year`)."""
    return reg["utility_flow_year"]


def utility_flow_facts(reg, fresh, key):
    u = fresh["utilities"][key]
    return {"publisher": reg["utilities"][key], "source": reg["utility_flow_source"], "page": u["page"],
            "year": flow_year(reg, key), "terms": u["terms"], "terms_read": u["terms_read"], "consent": reg["utility_list_consent"]}


def inputs_of(reg, fresh, relation, seen=None):
    """Ordered, de-duplicated list of the source facts a relation rests on, following built_from and nodes to the sources."""
    seen = seen if seen is not None else set()
    if relation in seen:
        return []
    seen.add(relation)
    node = reg["tables"].get(relation) or reg["nodes"].get(relation)
    if node is None:
        raise KeyError(f"{relation} is in neither `tables` nor `nodes` of the register")
    out = []
    for pid in node.get("publishers", []):
        if pid == "utility_lists":
            out.extend(utility_facts(reg, fresh, k) for k in reg["utilities"])
        elif pid == "utility_flow":
            out.extend(utility_flow_facts(reg, fresh, k) for k in reg["utilities"])
        else:
            out.append(publisher_facts(reg, fresh, pid))
    for dep in node.get("built_from", []):
        if dep in (reg.get("unserved") or {}):
            continue          # an internal relation: it is shown as a label, and nothing it rests on is shown as an input of this table
        out.extend(inputs_of(reg, fresh, dep, seen))
    unique, keys = [], set()
    for f in out:
        k = (f["publisher"], f["source"], f["page"])
        if k not in keys:
            keys.add(k)
            unique.append(f)
    return unique


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def render(reg, fresh, relation, indent):
    """The lines of one table's block (without the markers), at `indent` spaces."""
    node = reg["tables"][relation]
    pad = " " * indent
    lines = [f"{pad}meta:"]
    if reg["keys"].get(relation):
        lines.append(f"{pad}  key: {_q(reg['keys'][relation])}")
    if node.get("exists_since"):
        lines.append(f"{pad}  exists_since: {_q(node['exists_since'])}")
    if node.get("built_from"):
        unserved = reg.get("unserved") or {}
        shown = [_q(unserved[d]) if d in unserved else d for d in node["built_from"]]
        lines.append(f"{pad}  built_from: [{', '.join(shown)}]")
    lines.append(f"{pad}  inputs:")
    for f in inputs_of(reg, fresh, relation):
        lines.append(f"{pad}    - {{" + ", ".join(f"{k}: {_q(f[k])}" for k in ("source", "publisher", "page", "year", "terms", "terms_read", "consent")) + "}")
    return lines


def doc_name(relation):
    """The dbt doc block that holds a table's readable inputs (doc names allow letters, digits and underscores only)."""
    return "catalogue_inputs__" + relation.replace(".", "__")


def doc_call(relation):
    return "{{ doc('" + doc_name(relation) + "') }}"


def _cell(text, role=None):
    """One table cell: a leading address becomes a link named by its host and, when given, its role in brackets (so the page and the terms links of
    one row are not the same words); any text after the address stays; the pipe is escaped."""
    text = str(text).replace("|", "\\|")
    if text.startswith("http"):
        url, _, rest = text.partition(" ")
        host = url.split("//", 1)[1].split("/", 1)[0]
        return f"[{host}{f' ({role})' if role else ''}]({url})" + (f" {rest}" if rest else "")
    return text


def render_doc(reg, fresh, relation):
    """The doc block of one table: the heading and the inputs as a table, from the same facts as `meta.inputs`, with the labels of the register."""
    labels = reg["inputs_table"]
    cols = labels["columns"]
    roles = labels.get("link_roles") or {}
    lines = ["{% docs " + doc_name(relation) + " %}", f"**{labels['heading']}**", "", "| " + " | ".join(cols.values()) + " |", "|" + "---|" * len(cols)]
    for f in inputs_of(reg, fresh, relation):
        lines.append("| " + " | ".join(_cell(f[k], roles.get(k)) for k in cols) + " |")
    lines.append("{% enddocs %}")
    return lines


def catalogue_only(source, table):
    """True for a relation declared for the catalogue and C43 alone (#1172): dbt holds no grant on it and nothing of dbt reads it. The flag is the
    table's `config.meta.catalogue_only` when it has one, else its source's `meta.catalogue_only`, as dbt's config inheritance resolves it (#1489)."""
    own = (table.get("config") or {}).get("meta") or {}
    return (own["catalogue_only"] if "catalogue_only" in own else (source.get("meta") or {}).get("catalogue_only")) is True


def inventory():
    """[(source.table, table)] of every dbt source table whose config.meta holds a row of the source inventory (`inventory`), in file order."""
    out = []
    for name in api_exposures.SOURCE_FILES:
        for s in yaml.safe_load((HERE / "models" / name).read_text(encoding="utf-8"))["sources"]:
            out.extend((f"{s['name']}.{t['name']}", t) for t in s["tables"] if "inventory" in ((t.get("config") or {}).get("meta") or {}))
    return out


def _published(p):
    """The latest year a publisher's page listed and the date it was read; the flow source's record (decision 0049) holds one per utility."""
    if "utilities" in p:
        own = "".join(f"; {u} {i['checked']}" for u, i in p["utilities"].items() if "checked" in i)
        return ", ".join(f"{u} FY{i['fiscal_year']}" for u, i in p["utilities"].items()) + f" (checked {p['checked']}{own})"
    return "not read yet" if p["fiscal_year"] is None else f"FY{p['fiscal_year']} (checked {p['checked']})"


def _held(text):
    """The vintage held, as the row writes it; `docs/key_numbers.json <block>.<field>` is read there, one value per utility."""
    if not text.startswith("docs/key_numbers.json "):
        return text
    block, field = text.split(" ", 1)[1].split(".")
    keys = json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8"))[block]
    return ", ".join(f"{u} FY{keys[u][field]}" for u in sorted(keys))


ERAS = ("western", "reiwa")


HELD = re.compile(r"dt\.ingest\.[a-z_][a-z0-9_]*:[a-z_][a-z0-9_]*")


def _release_problem(rule):
    """Why `rule` is not a release rule, or None: `{pattern: <regex with one group, the year>, era: western | reiwa}` (a page read for its
    years), `{held: "dt.ingest.<module>:<function>"}` (the loader's own test of which fiscal years its held files complete, for a page a
    machine may not read; with `utilities: [<NAME>, ...]` it is asked once per utility) or `{none: <reason>}`."""
    if not isinstance(rule, dict):
        return f"no `release` rule (got {rule!r})"
    if set(rule) == {"none"}:
        return None if isinstance(rule["none"], str) and rule["none"].strip() else "`none` needs its reason"
    if set(rule) in ({"held"}, {"held", "utilities"}):
        u = rule.get("utilities", ["ALL"])
        if not (isinstance(u, list) and u and all(isinstance(x, str) and x.isupper() for x in u) and len(set(u)) == len(u)):
            return f"`utilities` of a `held` rule is a list of distinct utility names in capitals, got {u!r}"
        if not (isinstance(rule["held"], str) and HELD.fullmatch(rule["held"])):
            return f"`held` names a function of a dt.ingest module as \"dt.ingest.<module>:<function>\", got {rule['held']!r}"
        module, function = rule["held"].split(":")
        path = REPO.joinpath(*module.split(".")).with_suffix(".py")
        defined = {n.name for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)} if path.is_file() else set()
        return None if function in defined else f"`held` names {rule['held']!r}, which is not a function defined in {module}"
    if set(rule) != {"pattern", "era"} or rule["era"] not in ERAS:
        return f"a release rule is {{pattern, era: {' | '.join(ERAS)}}}, {{held: <module>:<function>}} or {{none: <reason>}}, got {rule!r}"
    try:
        groups = re.compile(rule["pattern"]).groups
    except (re.error, TypeError) as e:
        return f"the pattern {rule['pattern']!r} does not compile: {e}"
    return None if groups == 1 else f"the pattern {rule['pattern']!r} has {groups} groups; it needs one, the year"


def held_year(text, utility=None):
    """The fiscal year held, from the row's `held` as it is written: `docs/key_numbers.json <block>.<field>` read for `utility`, else the first
    `FY<year>` of the text; None when it names none (`not recorded`, a file date)."""
    if text.startswith("docs/key_numbers.json "):
        block, field = text.split(" ", 1)[1].split(".")
        value = json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8"))[block].get(utility, {}).get(field)
        return value if type(value) is int else None
    m = re.search(r"\bFY(\d{4})\b", text)
    return int(m.group(1)) if m else None


def releases():
    """The release watcher's rows (dt/ingest/release_check.py): one per inventory row, and one per utility for the flow source and for a
    `held` rule that names `utilities`, as
    {inventory, family, utility, page, release, held, problem}. `family` is the loader family's key, or None for a publisher no family loads;
    `problem` says why the rule is not one, or is None. The flow source's rules are `config.meta.release.utilities`, beside its
    `published_through` (whose shape dt/publish/freshness_rows.py reads), and its pages are `config.meta.release.pages` (load_published())."""
    out = []
    for _, t in inventory():
        m = t["config"]["meta"]
        key = m["inventory"]
        family = key if key in pgdt_loaders.FAMILIES else None
        p = m["published_through"]
        if "utilities" in p:
            pages = load_published()[1]
            rules = ((m.get("release") or {}).get("utilities")) or {}
            for u in p["utilities"]:
                rule = rules.get(u)
                out.append({"inventory": key, "family": family, "utility": u, "page": pages[u]["page"], "release": rule,
                            "held": held_year(m["held"], u), "problem": _release_problem(rule)})
            out.extend({"inventory": key, "family": family, "utility": u, "page": None, "release": rules[u], "held": None,
                        "problem": "a rule for a utility the record does not list"} for u in rules if u not in p["utilities"])
        else:
            rule = p.get("release")
            # a `held` rule of named utilities: one row per utility, each released when its own files are held (#1764)
            each = rule.get("utilities") if isinstance(rule, dict) and "held" in rule else None
            out.extend({"inventory": key, "family": family, "utility": u, "page": p["page"], "release": rule,
                        "held": held_year(m["held"], u), "problem": _release_problem(rule)}
                       for u in (each if isinstance(each, list) and each else [None]))
    return out


def completeness_blocks():
    """{source.table: table} of every dbt source table whose freshness is completeness, a `loaded_at_query` (the rule of sources_inputs.yml)."""
    return {f"{s['name']}.{t['name']}": t for name in api_exposures.SOURCE_FILES
            for s in yaml.safe_load((HERE / "models" / name).read_text(encoding="utf-8"))["sources"] for t in s["tables"]
            if "loaded_at_query" in t and "freshness" in t}


def completeness_problems():
    """Why an inventory row's `completeness` names no relation with a `loaded_at_query` block; empty when each does."""
    blocks = completeness_blocks()
    return [f"the inventory row {t['config']['meta']['inventory']}: `completeness` names {c!r}, which has no loaded_at_query block"
            for _, t in inventory() if (c := t["config"]["meta"].get("completeness")) is not None and c not in blocks]


def inventory_doc():
    """The doc block source_inventory: one line per public source, from the rows of `inventory()` and their freshness blocks, with the
    completeness block a row's `completeness` names."""
    blocks = completeness_blocks()
    families = pgdt_loaders.FAMILIES
    publishers = yaml.safe_load(REGISTER.read_text(encoding="utf-8"))["publishers"]
    lines = ["{% docs source_inventory %}", "**Public sources: what each publisher has published, what PGDT holds, and how it is kept fresh**", "",
             "| Source | Publisher page | Latest FY published | FY held | Ingested by | Freshness |", "|---|---|---|---|---|---|"]
    for relation, t in inventory():
        m = t["config"]["meta"]
        key = m["inventory"]
        label = families[key].source if key in families else publishers[key]["source"]
        p = m["published_through"]
        page = "the ten utilities' pages (the flow source's `release.pages`)" if "utilities" in p else p["page"]
        f = t.get("freshness")
        fresh = f"warn after {f['warn_after']['count']} days, error after {f['error_after']['count']} days" if f else m["no_freshness"]
        if m.get("completeness") in blocks:
            c = blocks[m["completeness"]]["freshness"]
            fresh += (f"; completeness on {m['completeness']}: warn after {c['warn_after']['count']} days, "
                      f"error after {c['error_after']['count']}")
        cells = (f"{label} ({relation})", page, _published(p), _held(m["held"]), m["ingested_by"], fresh)
        lines.append("| " + " | ".join(_cell(c, "source page" if i == 1 else None) for i, c in enumerate(cells)) + " |")
    lines.append("{% enddocs %}")
    return lines


API_STORE = REPO / "dt" / "api" / "store.py"
WRITE = re.compile(r"INSERT INTO (?P<rel>\w+\.\w+) \((?P<cols>[^)]*)\)|UPDATE (?P<urel>\w+\.\w+) SET (?P<set>.*?) WHERE")


def api_writes(path=API_STORE):
    """{(schema.table, column): [constant, ...]} of every column a module-level SQL constant of dt/api/store.py inserts or updates, read from its text."""
    out = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            continue
        for target in node.targets:
            for m in WRITE.finditer(node.value.value) if isinstance(target, ast.Name) else ():
                cols = m["cols"].split(",") if m["rel"] else re.findall(r"(\w+)\s*=", m["set"])
                for c in cols:
                    out.setdefault((m["rel"] or m["urel"], c.strip()), []).append(target.id)
    return out


def personal_data():
    """[(schema.table, column, class)] of every declared column whose config.meta.personal_data is not `none`, in file order."""
    out = []
    for _, doc in api_exposures.source_documents(HERE):
        for s in doc.get("sources") or []:
            for t in s.get("tables") or []:
                for c in t.get("columns") or []:
                    cls = ((c.get("config") or {}).get("meta") or {}).get("personal_data")
                    if cls not in (None, "none"):
                        out.append((f"{s.get('schema') or s['name']}.{t.get('identifier') or t['name']}", c["name"], cls))
    return out


def table_retention():
    """{schema.table: its retention as configured} of every declared table whose config.meta carries `retention` (#1802)."""
    out = {}
    for _, doc in api_exposures.source_documents(HERE):
        for s in doc.get("sources") or []:
            for t in s.get("tables") or []:
                r = ((t.get("config") or {}).get("meta") or {}).get("retention")
                if r is not None:
                    out[f"{s.get('schema') or s['name']}.{t.get('identifier') or t['name']}"] = r
    return out


NONE_CONFIGURED = "none configured"
PROFILE = "org.keycloak.userprofile.UserProfileProvider"


def _days(seconds):
    return NONE_CONFIGURED if seconds in (None, "") else f"{int(seconds) / 86400:g} days"


def identity_provider(reg):
    """The members' realm as the inventory reads it (#1802): its user-profile attributes, in file order, and the retention of its login and admin
    events, computed from eventsExpiration and adminEventsExpiration (seconds; a realm attribute in Keycloak's export), never typed."""
    realm = json.loads((REPO / reg["identity_provider"]["realm"]).read_text(encoding="utf-8"))
    names = [a["name"] for c in realm.get("components", {}).get(PROFILE, []) for cfg in c.get("config", {}).get("kc.user.profile.config", [])
             for a in json.loads(cfg).get("attributes", [])]
    admin = realm.get("adminEventsExpiration", (realm.get("attributes") or {}).get("adminEventsExpiration"))
    return {"attributes": names,
            "login": _days(realm.get("eventsExpiration")) if realm.get("eventsEnabled") else "not recorded (events off)",
            "admin": _days(admin) if realm.get("adminEventsEnabled") else "not recorded (admin events off)"}


def realm_problems(reg):
    """Why the register's identity_provider block does not match its realm or the class vocabulary; empty when it does."""
    ip, realm = reg["identity_provider"], identity_provider(reg)["attributes"]
    classes = set(yaml.safe_load((HERE / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["personal_data_classes"])
    out = [f"the realm {ip['realm']} declares the attribute {a}, which identity_provider.attributes does not classify" for a in realm if a not in ip["attributes"]]
    out += [f"identity_provider.attributes names {a}, which the realm {ip['realm']} lacks" for a in ip["attributes"] if a not in realm]
    out += [f"identity_provider classes {k} as {c}, not a class of var personal_data_classes"
            for k, c in (*ip["attributes"].items(), *ip["events"].items(), *ip["admin_events"].items()) if c not in classes]
    return out


def personal_data_doc(reg):
    """The doc block personal_data_inventory (#1780, #1802): one line per column of a personal-data class other than `none`, where the API writes it
    and its table's retention as configured; then the identity provider's user-profile attributes, login events and admin events, from its realm."""
    writes, kept = api_writes(), table_retention()
    lines = ["{% docs personal_data_inventory %}", "**Personal data: what PDDT holds of a member, by class (var personal_data_classes), with its retention as configured**", "",
             "| Store | Table or record | Field | Class | Retention as configured | Written by |", "|---|---|---|---|---|---|"]
    for rel, col, cls in personal_data():
        where = ", ".join(f"dt/api/store.py {k}" for k in writes.get((rel, col), [])) or "not written by the API"
        r = kept.get(rel) or {}
        retention = f"{r['period_days']} days ({r['enforced_by']})" if r.get("period_days") is not None else NONE_CONFIGURED
        lines.append(f"| pgdt_pub | {rel} | {col} | {cls} | {retention} | {where} |")
    ip, realm = reg["identity_provider"], identity_provider(reg)
    store = f"identity provider ({ip['realm']})"
    lines += [f"| {store} | user profile | {a} | {ip['attributes'][a]} | {NONE_CONFIGURED} | Keycloak |" for a in realm["attributes"] if a in ip["attributes"]]
    for record, fields in (("login", ip["events"]), ("admin", ip["admin_events"])):
        lines += [f"| {store} | {record} events | {f} | {c} | {realm[record]} | Keycloak |" for f, c in fields.items()]
    lines += ["", "The gateway's logs and every backup copy are outside this inventory.", "{% enddocs %}"]
    return lines


SCHEDULE = REPO / "docs" / "security" / "retention_schedule.md"
SCHEDULE_BEGIN = "<!-- retention-schedule:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
SCHEDULE_END = "<!-- retention-schedule:end -->"
TRIGGERS = {"age": "the row's age"}


def retention_schedule(reg):
    """[(store, record, period, trigger, legal basis, enforced by)] (#1974): each declared table whose `retention` meta carries a period, then
    the register's records no table's meta enforces (`retention_schedule`), with a realm's period read from the realm beside the ruled one. A table with a
    period and no known `rule` or no `basis` is refused."""
    rows = []
    for rel, r in table_retention().items():
        if r.get("period_days") is None:
            continue
        if r.get("rule") not in TRIGGERS or not str(r.get("basis") or "").strip():
            raise ValueError(f"{rel}: a retention period needs a rule ({', '.join(TRIGGERS)}) and a basis")
        rows.append(("pgdt_pub", rel, f"{r['period_days']} days", TRIGGERS[r["rule"]], r["basis"], r["enforced_by"]))
    realm = identity_provider(reg)
    for e in reg["retention_schedule"]:
        period = e["period"] + (f" (the realm: {realm[e['realm']]})" if e.get("realm") else "")
        enforced = e["enforced_by"] if e["enforced_by"] is not None else f"none yet: {e['follow_up']}"
        rows.append((e["store"], e["record"], period, e["trigger"], e["basis"], enforced))
    return rows


def schedule_block(reg):
    """The lines between the retention schedule's markers: the table, then the declared tables that need no row."""
    lines = ["| Store | Record | Period | Trigger | Legal basis | Enforced by |", "|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in retention_schedule(reg)]
    personal = {rel for rel, _, _ in personal_data()}
    none = sorted(rel for rel in table_retention() if rel not in personal)
    if none:
        lines += ["", "Declared tables with no personal field, so no row: " + ", ".join(none) + "."]
    return lines


def _marked(text, name, begin, end, block):
    """`text` with the lines between its one `begin` and one `end` line replaced by `block`; refused when a marker is missing."""
    lines = text.split("\n")
    if lines.count(begin) != 1 or lines.count(end) != 1 or lines.index(begin) > lines.index(end):
        raise SystemExit(f"{name} needs one {begin!r} line, then one {end!r} line")
    i, j = lines.index(begin), lines.index(end)
    return "\n".join(lines[: i + 1] + block + lines[j:])


def schedule_text(text, reg):
    """docs/security/retention_schedule.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, SCHEDULE.name, SCHEDULE_BEGIN, SCHEDULE_END, schedule_block(reg))


LOG_INVENTORY = REPO / "docs" / "security" / "log_inventory.md"
LOG_BEGIN = "<!-- log-inventory:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
LOG_END = "<!-- log-inventory:end -->"
CADDYFILE = REPO / "conf" / "gateway" / "Caddyfile"
PUB_GRANTS = REPO / "db" / "pub" / "grants.yml"
CADDY_LOG = re.compile(r"^\s*log(\s|\{|$)", re.M)


def log_switches(reg, caddyfile=None):
    """{switch: on} of what turns a log sink on in configuration (#2097): the realm's two event flags, and a `log` directive in the Caddyfile."""
    realm = json.loads((REPO / reg["identity_provider"]["realm"]).read_text(encoding="utf-8"))
    caddy = "\n".join(ln.split("#")[0] for ln in (caddyfile or CADDYFILE).read_text(encoding="utf-8").splitlines())
    return {"eventsEnabled": bool(realm.get("eventsEnabled")), "adminEventsEnabled": bool(realm.get("adminEventsEnabled")),
            "log": bool(CADDY_LOG.search(caddy))}


def constant_keys(ref):
    """The keys (a dict), the items (a tuple or list) or the sorted members (a set or frozenset) of the module-level constant `<path>:<NAME>`, read
    with ast, never imported; an item that names a module-level string constant is its value."""
    path, name = ref.split(":")
    body = ast.parse((REPO / path).read_text(encoding="utf-8")).body
    strings = {t.id: n.value.value for n in body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
               for t in n.targets if isinstance(t, ast.Name)}

    def item(k):
        return strings[k.id] if isinstance(k, ast.Name) else ast.literal_eval(k)

    for node in body:
        target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0] if isinstance(node, ast.Assign) else None
        if isinstance(target, ast.Name) and target.id == name and node.value is not None:
            value = node.value
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in ("frozenset", "set") and len(value.args) == 1:
                value = value.args[0]
            if isinstance(value, ast.Set):
                return sorted(item(k) for k in value.elts)
            return [item(k) for k in value.keys] if isinstance(value, ast.Dict) else list(ast.literal_eval(value))
    raise ValueError(f"{ref}: no module-level constant of that name")


def readers(table, grants=None):
    """The roles of db/pub/grants.yml whose `select` reaches `table`, a pattern such as `pub.*` included; a column-level grant names its columns."""
    out = []
    for role, g in yaml.safe_load((grants or PUB_GRANTS).read_text(encoding="utf-8"))["roles"].items():
        for p in (g or {}).get("select") or []:
            for pattern, cols in (p.items() if isinstance(p, dict) else [(p, None)]):
                if fnmatch.fnmatchcase(table, pattern):
                    out.append(role + (f" ({', '.join(cols)} only)" if cols else ""))
    return out


def log_inventory(reg):
    """[(layer, sink, written by, events, format, stored in, used for, read by, retention)] of each register entry whose switch is on, with its
    events, readers and retention period read where the entry points (#2097)."""
    on, periods = log_switches(reg), {row[1]: row[2] for row in retention_schedule(reg)}
    rows = []
    for e in reg["log_inventory"]:
        if e.get("present_while") and not on[e["present_while"]]:
            continue
        ev, rd, rt = e["events"], e["read_by"], e["retention"]
        events = ", ".join(constant_keys(ev["from"])) + f" ({ev['from']})" if isinstance(ev, dict) else ev
        read = ", ".join(readers(rd["grants"])) + " (db/pub/grants.yml)" if isinstance(rd, dict) else rd
        kept = f"{periods[rt['schedule']]} (docs/security/retention_schedule.md, {rt['schedule']})" if isinstance(rt, dict) else rt
        rows.append((e["layer"], e["sink"], e["written_by"], events, e["format"], e["stored_in"], e["used_for"], read, kept))
    return rows


def log_block(reg):
    """The lines between the log inventory's markers: the table, then the one sentence on metrics."""
    lines = ["| Layer | Sink | Written by | Events | Format | Stored in | Used for | Read by | Retention |", "|---|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in log_inventory(reg)]
    return lines + ["", "The API's request metrics (dt/api/telemetry.py, OpenTelemetry) are not a log: they are counts and durations, with no event record."]


def log_text(text, reg):
    """docs/security/log_inventory.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, LOG_INVENTORY.name, LOG_BEGIN, LOG_END, log_block(reg))


AUTH_MATRIX = REPO / "docs" / "security" / "authorisation_matrix.md"
AUTH_BEGIN = "<!-- authorisation-matrix:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
AUTH_END = "<!-- authorisation-matrix:end -->"
API_SPEC = REPO / "dt" / "api" / "openapi.yaml"


def _spec(spec=None):
    return spec if spec is not None else yaml.safe_load(API_SPEC.read_text(encoding="utf-8"))


def body_fields(op, spec=None):
    """The top-level properties of the request body of the contract operation `<METHOD> <path>`, its first media type's schema, $ref resolved."""
    spec = _spec(spec)
    method, path = op.split(" ", 1)
    schema = next(iter(spec["paths"][path][method.lower()]["requestBody"]["content"].values()))["schema"]
    if "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    return list(schema["properties"])


def _fact(v, spec=None):
    """A matrix cell from the register: text as written, `{from: ref}` the constant's items, `{body: op}` its body's fields; a list joined by spaces."""
    if isinstance(v, list):
        return " ".join(_fact(x, spec) for x in v).replace(" ;", ";")
    if isinstance(v, dict) and "from" in v:
        return ", ".join(constant_keys(v["from"])) + f" ({v['from']})"
    if isinstance(v, dict) and "body" in v:
        return ", ".join(body_fields(v["body"], spec)) + f" (dt/api/openapi.yaml, the request body of {v['body']})"
    return v


def family_paths(family):
    """The family's path patterns: its list, or the items of the constant its `{from: ref}` names."""
    p = family["paths"]
    return constant_keys(p["from"]) if isinstance(p, dict) else list(p)


def path_matches(pattern, template):
    """Whether a contract path template matches a pattern: `*` is one segment, a trailing `/**` none or more, anything else is literal."""
    rx = re.escape(pattern).replace(r"/\*\*", "(/[^/]+)*").replace(r"\*", "[^/]+")
    return re.fullmatch(rx, template) is not None


def operations(spec=None):
    """Every (METHOD, path) the matrix must cover: each operation of the contract, OPEN_PATHS' GETs and the back-channel logout POST."""
    ops = {(m.upper(), p) for p, item in _spec(spec)["paths"].items() for m in item if m in ("get", "post", "put", "patch", "delete")}
    ops |= {("GET", p) for p in constant_keys("dt/api/app.py:OPEN_PATHS")}
    return ops | {("POST", ast.literal_eval(_constant_node("dt/api/app.py", "BACKCHANNEL_LOGOUT_PATH")))}


def _constant_node(path, name):
    for node in ast.parse((REPO / path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise ValueError(f"{path}:{name}: no module-level constant of that name")


def matrix_problems(families, ops):
    """Each operation that no family or more than one family matches, named; empty when every operation falls in exactly one."""
    out = []
    for method, path in sorted(ops, key=lambda o: (o[1], o[0])):
        hit = [f["family"] for f in families if method in f["methods"] and any(path_matches(p, path) for p in family_paths(f))]
        if len(hit) != 1:
            out.append(f"{method} {path} matches {len(hit)} authorisation_matrix families" + (f" ({', '.join(hit)})" if hit else ""))
    return out


def authorisation_matrix(reg, spec=None):
    """[(paths, methods, function level, data level, field level, refusal words)] of each family of the register's `authorisation_matrix` (#2111)."""
    rows = []
    for f in reg["authorisation_matrix"]:
        paths = _fact(f["paths"]) if isinstance(f["paths"], dict) else ", ".join(f["paths"])
        data = f["data_level"] + (f" ({'; '.join(f['anchors'])})" if f.get("anchors") else "")
        fields = f"read: {_fact(f['field_level']['read'], spec)}; write: {_fact(f['field_level']['write'], spec)}"
        rows.append((paths, ", ".join(f["methods"]), f["function_level"], data, fields, ", ".join(f["refusals"])))
    return rows


def matrix_block(reg):
    """The lines between the authorisation matrix's markers: the table, then the one sentence on HEAD."""
    lines = ["| Paths | Methods | Function level | Data level | Field level (read; write) | Refusal words |", "|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in authorisation_matrix(reg)]
    return lines + ["", "HEAD is served as GET, through the same rules. A pattern's `*` is one path segment and a trailing `/**` none or more; "
                    "`unauthorised:*` is every refusal word of a token that does not verify."]


def matrix_text(text, reg):
    """docs/security/authorisation_matrix.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, AUTH_MATRIX.name, AUTH_BEGIN, AUTH_END, matrix_block(reg))


SESSIONS = REPO / "docs" / "security" / "session_inventory.md"
SESSIONS_BEGIN = "<!-- session-inventory:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
SESSIONS_END = "<!-- session-inventory:end -->"
SESSION_LIMITER = "user-session-limits"  # Keycloak's provider id of the user session count limiter
NO_SESSION_LIMIT = "no limit configured: each sign-in opens its own session; signing out ends that session (back-channel logout by sid or sub)"
NIST_LINE = "NIST SP 800-63B comparison (V7.1.1): not assessed here: the self-assessment (#1454) records it."


def _period(seconds):
    """Seconds as whole hours, else whole minutes, else seconds."""
    s = int(seconds)
    n, unit = (s // 3600, "hour") if s and s % 3600 == 0 else (s // 60, "minute") if s and s % 60 == 0 else (s, "second")
    return f"{n} {unit}" + ("" if n == 1 else "s")


ARITHMETIC = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.FloorDiv: lambda a, b: a // b,
              ast.Pow: lambda a, b: a**b}


def _integer_or_literal(node, known):
    """A literal, or an integer built from literals and the earlier module-level names `known` with + - * // **; never imported."""
    if isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
        a, b = (known[n.id] if isinstance(n, ast.Name) and n.id in known else _integer_or_literal(n, known) for n in (node.left, node.right))
        if not all(type(x) is int for x in (a, b)):
            raise ValueError(f"{ast.unparse(node)}: not integer arithmetic")
        return ARITHMETIC[type(node.op)](a, b)
    return ast.literal_eval(node)


def _module_constant(ref):
    """The value of `<path>:<NAME>`: a Python module-level constant read with ast (a name of a tuple assignment too, and integer arithmetic on
    literals and earlier names), a TypeScript `export const NAME = <integer>;` line, or the dotted key NAME of a JSON or YAML file."""
    path, name = ref.split(":")
    text = (REPO / path).read_text(encoding="utf-8")
    if path.endswith(".ts"):
        m = re.search(rf"^export const {re.escape(name)} = (\d+);", text, re.M)
        if not m:
            raise ValueError(f"{ref}: no exported integer constant of that name")
        return int(m[1])
    if path.endswith((".json", ".yml", ".yaml")):
        value = yaml.safe_load(text)
        for key in name.split("."):
            value = value[key]
        return value
    known = {}
    for node in ast.parse(text).body:
        for target in node.targets if isinstance(node, ast.Assign) else []:
            tuple_ = isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(target.elts) == len(node.value.elts)
            for t, v in zip(target.elts, node.value.elts) if tuple_ else [(target, node.value)]:
                if isinstance(t, ast.Name) and t.id == name:
                    return _integer_or_literal(v, known)
                if isinstance(t, ast.Name):
                    try:
                        known[t.id] = _integer_or_literal(v, known)
                    except (ValueError, TypeError, SyntaxError):
                        known.pop(t.id, None)
    raise ValueError(f"{ref}: no module-level constant of that name")


def session_limits(realm):
    """The concurrent-session cell from the realm's authenticationFlows: each enabled user session count limiter with its configured limits."""
    configs = {c.get("alias"): c.get("config") or {} for c in realm.get("authenticatorConfig", [])}
    out = []
    for flow in realm.get("authenticationFlows", []):
        for e in flow.get("authenticationExecutions", []):
            if e.get("authenticator") == SESSION_LIMITER and e.get("requirement") != "DISABLED":
                c = configs.get(e.get("authenticatorConfig"), {})
                out.append(f"at most {c.get('userRealmLimit', 'not set')} per account in the realm and {c.get('userClientLimit', 'not set')} per client "
                           f"(Keycloak's user session count limiter, flow {flow.get('alias')}); at the limit: {c.get('behavior', 'not set')}")
    return "; ".join(out) or NO_SESSION_LIMIT


def _session_fact(v, realm):
    """A session cell from the register: text as written, `{realm: key}` that realm period, `{constant: ref}` a constant period, `{count: ref}` a number."""
    if isinstance(v, list):
        return " ".join(_session_fact(x, realm) for x in v).replace(" ;", ";")
    if isinstance(v, dict) and "realm" in v:
        return f"{_period(realm[v['realm']])} (the realm's {v['realm']})"
    if isinstance(v, dict) and "constant" in v:
        return f"{_period(_module_constant(v['constant']))} ({v['constant'].replace(':', ' ')})"
    if isinstance(v, dict) and "count" in v:
        return f"{_module_constant(v['count'])} ({v['count'].replace(':', ' ')})"
    return v


def session_inventory(reg):
    """[(layer, session, created by, inactivity timeout, maximum lifetime, concurrent sessions, ended by, re-authentication, set by)] of each entry
    of the register's `session_inventory` (#2134), every period read from the realm or a module constant."""
    realm = json.loads((REPO / reg["identity_provider"]["realm"]).read_text(encoding="utf-8"))
    rows = []
    for e in reg["session_inventory"]:
        concurrent = session_limits(realm) if e["concurrent"] == "realm" else _session_fact(e["concurrent"], realm)
        rows.append((e["layer"], e["holder"], e["created_by"], _session_fact(e["idle"], realm), _session_fact(e["lifetime"], realm), concurrent,
                     e["ended_by"], e["reauthentication"], e["set_by"]))
    return rows


def session_block(reg):
    """The lines between the session inventory's markers: the table, then the line on NIST SP 800-63B."""
    lines = ["| Layer | Session | Created by | Inactivity timeout | Maximum lifetime | Concurrent sessions | Ended by | Re-authentication | Set by |",
             "|---|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in session_inventory(reg)]
    return lines + ["", NIST_LINE]


def session_text(text, reg):
    """docs/security/session_inventory.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, SESSIONS.name, SESSIONS_BEGIN, SESSIONS_END, session_block(reg))


CRYPTO = REPO / "docs" / "security" / "crypto_inventory.md"
CRYPTO_BEGIN = "<!-- crypto-inventory:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
CRYPTO_END = "<!-- crypto-inventory:end -->"
CBOM_TYPES = ("algorithm", "certificate", "protocol", "related-crypto-material")   # CycloneDX 1.6 cryptoProperties.assetType
COMPOSE = REPO / "conf" / "gateway" / "compose.yaml"


def not_configured(product):
    return f"not configured in the repository: {product}'s default; the self-assessment (#1454) records it"


def _crypto_fact(v, realm, used_in):
    """A crypto cell from the register (the forms the register's comment names), read from the realm, the Caddyfile, compose or the code."""
    if isinstance(v, list):
        return " ".join(_crypto_fact(x, realm, used_in) for x in v).replace(" ,", ",")
    if not isinstance(v, dict):
        return v
    if "constant" in v:
        value = _module_constant(v["constant"])
        return f"{', '.join(value) if isinstance(value, list) else value} ({v['constant'].replace(':', ' ')})"
    if "not_configured" in v:
        return not_configured(v["not_configured"])
    if "realm" in v:
        return f"{v['realm']}: {realm[v['realm']]} (the realm)" if v["realm"] in realm else not_configured("Keycloak")
    if "client" in v:
        [client] = [c for c in realm.get("clients", []) if c.get("clientId") == v["client"]]
        value = (client.get("attributes") or {}).get(v["attribute"])
        return not_configured("Keycloak") if value is None else f"{v['attribute']}: {value} (the realm's client {v['client']})"
    if "component" in v:
        found = [c.get("providerId") for c in (realm.get("components") or {}).get(v["component"], [])]
        return f"{', '.join(found)} (the realm's {v['component']})" if found else not_configured("Keycloak")
    if "password_policy" in v:
        m = re.search(rf"\b{re.escape(v['password_policy'])}\(([^)]*)\)", realm.get("passwordPolicy") or "")
        return f"{v['password_policy']}({m[1]}) (the realm's passwordPolicy)" if m else not_configured("Keycloak")
    if "caddy" in v:
        lines = [ln.split("#")[0].strip() for ln in CADDYFILE.read_text(encoding="utf-8").splitlines()]
        hit = [ln for ln in lines if ln.split(" ", 1)[0] == v["caddy"]]
        return f"{hit[0]} (conf/gateway/Caddyfile)" if hit else not_configured("Caddy")
    if "compose" in v:
        services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
        hit = [(name, s["environment"][v["compose"]]) for name, s in services.items() if v["compose"] in (s.get("environment") or {})]
        return ", ".join(f"{v['compose']}: {value} (conf/gateway/compose.yaml, service {name})" for name, value in hit) or not_configured("Docker Compose")
    if "calls" in v:
        missing = [p for p in used_in if v["calls"] not in (REPO / p).read_text(encoding="utf-8")]
        if missing:
            raise ValueError(f"crypto_inventory: {v['calls']} is not called in {', '.join(missing)}")
        return v["calls"]
    raise ValueError(f"crypto_inventory: no such fact {v!r}")


def crypto_inventory(reg):
    """[(asset type, use, algorithm or setting, key or certificate source, used in, may protect, may not protect, set by)] of each entry of the
    register's `crypto_inventory` (#2144), every setting read from the code or configuration that sets it. An unknown asset type is refused."""
    realm = json.loads((REPO / reg["identity_provider"]["realm"]).read_text(encoding="utf-8"))
    rows = []
    for e in reg["crypto_inventory"]:
        if e["asset_type"] not in CBOM_TYPES:
            raise ValueError(f"crypto_inventory: {e['use']}: asset_type {e['asset_type']!r} is not one of {', '.join(CBOM_TYPES)}")
        rows.append((e["asset_type"], e["use"], _crypto_fact(e["setting"], realm, e["used_in"]),
                     _crypto_fact(e["key_source"], realm, e["used_in"]), ", ".join(e["used_in"]), e["may_protect"], e["may_not_protect"], e["set_by"]))
    return rows


def crypto_block(reg):
    """The lines between the cryptographic inventory's markers: the table."""
    lines = ["| Asset type | Use | Algorithm or setting | Key or certificate source | Used in | May protect | May not protect | Set by |", "|---|---|---|---|---|---|---|---|"]
    return lines + ["| " + " | ".join(_cell(c) for c in row) + " |" for row in crypto_inventory(reg)]


def crypto_text(text, reg):
    """docs/security/crypto_inventory.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, CRYPTO.name, CRYPTO_BEGIN, CRYPTO_END, crypto_block(reg))


LIMITS = REPO / "docs" / "security" / "limit_inventory.md"
LIMITS_BEGIN = "<!-- limit-inventory:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->"
LIMITS_END = "<!-- limit-inventory:end -->"
LIMIT_SCOPES = ("request", "member", "organisation", "client address", "process")
ENGINE_LIMITS = REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "limits.py"
API_ROOT = REPO / "dt" / "api"
ASVS = REPO / "docs" / "security" / "vendor" / "asvs-5.0.0.csv"
LIMIT_NAME = re.compile(r"_MAX$|_MAX_|^READ_STATEMENT_TIMEOUT_MS$")
CADDY_DEFAULT = re.compile(r"\{\$(\w+):([^}]*)\}")


def caddy_zones(caddyfile=None):
    """{zone: {setting: text}} of each `zone <name> { ... }` of the Caddyfile's rate_limit blocks, with its key, window and events as written."""
    zones, name, depth = {}, None, 0
    for line in (caddyfile or CADDYFILE).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        m = re.fullmatch(r"zone (\S+) \{", line)
        if m and name is None:
            name, depth, zones[m[1]] = m[1], 0, {}
        if name is not None:
            depth += line.count("{") - line.count("}")
            word, _, rest = line.partition(" ")
            if word in ("key", "window", "events"):
                zones[name][word] = rest
            name = name if depth > 0 else None
    return zones


def _caddy_zone(zone):
    """A zone's value cell: its events per window per key, each `{$VARIABLE:default}` as its default, with the variables that override it."""
    z = caddy_zones()[zone]
    found = {k: CADDY_DEFAULT.fullmatch(z.get(k, "not recorded")) for k in ("events", "window")}
    events, window = (found[k][2] if found[k] else z.get(k, "not recorded") for k in ("events", "window"))
    overrides = ", ".join(found[k][1] for k in ("events", "window") if found[k])
    return (f"{events} requests per {window} per {z.get('key', 'not recorded')} (conf/gateway/Caddyfile zone {zone}"
            + (f"; the defaults, which {overrides} override" if overrides else "") + ")")


def _limit_value(v):
    """A limit's value cell: `{constant: ref}` the value read from the code, `{caddy_zone: zone}` the zone's defaults, text as written."""
    if isinstance(v, dict) and "constant" in v:
        return f"{_module_constant(v['constant'])} ({v['constant'].replace(':', ' ')})"
    if isinstance(v, dict) and "caddy_zone" in v:
        return _caddy_zone(v["caddy_zone"])
    return v


def code_limits(engine=None, api_root=None):
    """Every `<path>:<NAME>` a limit row must cover: each module-level name of limits.py and of dt/api/**/*.py ending in _MAX or holding _MAX_, a tuple
    assignment's names included, and READ_STATEMENT_TIMEOUT_MS; read with ast, named by the path in the repository whatever file is read."""
    files = [(ENGINE_LIMITS.relative_to(REPO).as_posix(), engine or ENGINE_LIMITS)]
    root = api_root or API_ROOT
    files += [((API_ROOT / p.relative_to(root)).relative_to(REPO).as_posix(), p) for p in sorted(root.rglob("*.py"))]
    out = set()
    for label, path in files:
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []:
                out |= {f"{label}:{t.id}" for t in (target.elts if isinstance(target, ast.Tuple) else [target])
                        if isinstance(t, ast.Name) and LIMIT_NAME.search(t.id)}
    return out


def limit_problems(reg, engine=None, api_root=None, caddyfile=None):
    """Each coverage or reference problem of the register's `limit_inventory` and `resource_demanding`, named; empty when every code limit and gateway
    zone has exactly one row, every scope is known, every path exists, every ASVS id is in the vendored CSV and every defence is a limit id."""
    rows, out = reg["limit_inventory"], []
    asvs = {r["req_id"] for r in csv.DictReader(ASVS.read_text(encoding="utf-8").splitlines())}
    for kind, wanted in (("constant", code_limits(engine, api_root)), ("caddy_zone", set(caddy_zones(caddyfile)))):
        for w in sorted(wanted):
            n = sum(isinstance(e["value"], dict) and e["value"].get(kind) == w for e in rows)
            if n != 1:
                out.append(f"{w} is in {n} limit_inventory rows; it needs exactly one")
    for e in rows:
        out += [f"{e['id']}: scope {e['scope']!r} is not one of {', '.join(LIMIT_SCOPES)}"] if e["scope"] not in LIMIT_SCOPES else []
        out += [f"{e['id']}: enforced_by {p} does not exist" for p in e["enforced_by"] if not (REPO / p).exists()]
        out += [f"{e['id']}: {a} is not an ASVS 5.0.0 requirement" for a in e["asvs"] if a not in asvs]
    ids = [e["id"] for e in rows]
    out += [f"limit_inventory: the id {i} is repeated" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for f in reg["resource_demanding"]:
        out += [f"{f['function']}: the defence {d} is not a limit id" for d in f["defences"] if d not in ids]
        out += [f"{f['function']}: {a} is not an ASVS 5.0.0 requirement" for a in f["asvs"] if a not in asvs]
    return out


def limit_inventory(reg):
    """([(id, bounds, scope, value, enforced by, when reached, ASVS)] of the register's `limit_inventory`, [(function, defences in order, ASVS)] of its
    `resource_demanding`) (#2193), every value read from the code or the Caddyfile that enforces it."""
    limits = [(e["id"], e["bounds"], e["scope"], " ".join(filter(None, (_limit_value(e["value"]), e["unit"]))), ", ".join(e["enforced_by"]), e["answer"], ", ".join(e["asvs"]))
              for e in reg["limit_inventory"]]
    bounds = {e["id"]: e["bounds"] for e in reg["limit_inventory"]}
    functions = [(f["function"], "; ".join(f"{d} ({bounds.get(d, 'not recorded')})" for d in f["defences"]), ", ".join(f["asvs"]))
                 for f in reg["resource_demanding"]]
    return limits, functions


def limit_block(reg):
    """The lines between the limits inventory's markers: the limits, then the resource-demanding functions."""
    limits, functions = limit_inventory(reg)
    lines = ["| Id | Bounds | Scope | Value | Enforced by | When reached | ASVS |", "|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in limits]
    lines += ["", "| Function | Defences in order | ASVS |", "|---|---|---|"]
    return lines + ["| " + " | ".join(_cell(c) for c in row) + " |" for row in functions]


def limit_text(text, reg):
    """docs/security/limit_inventory.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    return _marked(text, LIMITS.name, LIMITS_BEGIN, LIMITS_END, limit_block(reg))


def docs_text(reg, fresh):
    """dbt/models/catalogue_inputs.md: one doc block per declared table, in the register's order, then the source inventory and the personal-data inventory."""
    out = ["<!-- Written by dbt/catalogue_facts.py from dbt/catalogue_facts.yml, the source inventory's rows and the columns' personal-data classes. "
           "Do not edit by hand. -->", ""]
    for relation in reg["tables"]:
        out.extend(render_doc(reg, fresh, relation))
        out.append("")
    out.extend(inventory_doc())
    out.append("")
    out.extend(personal_data_doc(reg))
    out.append("")
    return "\n".join(out)


def description_refers_to_doc(sources_text, relation):
    """True if the declared table's `description` ends with the call to its doc block."""
    schema, table = relation.split(".", 1)
    d = yaml.safe_load(sources_text)
    for s in d["sources"]:
        if s["name"] == schema:
            for t in s["tables"]:
                if t["name"] == table:
                    return str(t.get("description", "")).rstrip().endswith(doc_call(relation))
    return False


def apply(text, reg, fresh, block=None):
    """sources.yml text with every marked block replaced by what the register produces, or by `block(name, indent)` when given (the lines of the
    block named `name`). Raises if a marker is unmatched."""
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        m = BEGIN.match(lines[i])
        out.append(lines[i])
        i += 1
        if not m:
            continue
        j = i
        while j < len(lines) and not END.match(lines[j]):
            if BEGIN.match(lines[j]):
                raise SystemExit(f"catalogue-facts:begin {m['table']} is followed by another begin before any end")
            j += 1
        if j == len(lines):
            raise SystemExit(f"catalogue-facts:begin {m['table']} has no end marker")
        out.extend(block(m["table"], len(m["indent"])) if block else render(reg, fresh, m["table"], len(m["indent"])))
        i = j
    return "\n".join(out)


def exposures_texts():
    """[(file, its text, the text with its one marked block rewritten from the code as it is now)] for dbt/models/exposures.yml (`api-routes`, from
    the routes) and dbt/models/page_exposures.yml (`web-pages`, from the pages)."""
    ax = api_exposures
    served, tables = ax.routes(), ax.declared()
    blocks = {ax.BLOCK: lambda indent: ax.render(served, tables, indent=indent),
              ax.PAGE_BLOCK: lambda indent: ax.render_pages(ax.page_routes(), served, tables, indent=indent)}
    out = []
    for path, own in ((ax.EXPOSURES, ax.BLOCK), (ax.PAGE_EXPOSURES, ax.PAGE_BLOCK)):
        text = path.read_text(encoding="utf-8")

        def block(name, indent, path=path, own=own):
            if name != own:
                raise SystemExit(f"dbt/models/{path.name} has a block {name!r}; its one block is {own!r}")
            return blocks[own](indent)

        out.append((path, text, apply(text, None, None, block)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    reg, fresh = load()
    text = SOURCES.read_text(encoding="utf-8")
    new = apply(text, reg, fresh)
    docs = docs_text(reg, fresh)
    exposures = exposures_texts()
    schedule_old = SCHEDULE.read_text(encoding="utf-8")
    schedule = schedule_text(schedule_old, reg)
    logs_old = LOG_INVENTORY.read_text(encoding="utf-8")
    logs = log_text(logs_old, reg)
    matrix_old = AUTH_MATRIX.read_text(encoding="utf-8")
    matrix = matrix_text(matrix_old, reg)
    sessions_old = SESSIONS.read_text(encoding="utf-8")
    sessions = session_text(sessions_old, reg)
    crypto_old = CRYPTO.read_text(encoding="utf-8")
    crypto = crypto_text(crypto_old, reg)
    limits_old = LIMITS.read_text(encoding="utf-8")
    limits = limit_text(limits_old, reg)
    if a.write:
        SOURCES.write_text(new, encoding="utf-8", newline="\n")
        DOCS.write_text(docs, encoding="utf-8", newline="\n")
        SCHEDULE.write_text(schedule, encoding="utf-8", newline="\n")
        LOG_INVENTORY.write_text(logs, encoding="utf-8", newline="\n")
        AUTH_MATRIX.write_text(matrix, encoding="utf-8", newline="\n")
        SESSIONS.write_text(sessions, encoding="utf-8", newline="\n")
        CRYPTO.write_text(crypto, encoding="utf-8", newline="\n")
        LIMITS.write_text(limits, encoding="utf-8", newline="\n")
        for path, _, new_exposures in exposures:
            path.write_text(new_exposures, encoding="utf-8", newline="\n")
        return 0
    if a.check:
        bad = []
        if new != text:
            bad.append("dbt/models/sources.yml is not what dbt/catalogue_facts.yml produces")
        if not DOCS.exists() or DOCS.read_text(encoding="utf-8") != docs:
            bad.append("dbt/models/catalogue_inputs.md is not what dbt/catalogue_facts.yml produces")
        if schedule != schedule_old:
            bad.append("docs/security/retention_schedule.md is not what the tables' retention and dbt/catalogue_facts.yml produce")
        if logs != logs_old:
            bad.append("docs/security/log_inventory.md is not what dbt/catalogue_facts.yml and the code and configuration it reads produce")
        if matrix != matrix_old:
            bad.append("docs/security/authorisation_matrix.md is not what dbt/catalogue_facts.yml and the code and contract it reads produce")
        if sessions != sessions_old:
            bad.append("docs/security/session_inventory.md is not what dbt/catalogue_facts.yml and the realm and the constants it reads produce")
        if crypto != crypto_old:
            bad.append("docs/security/crypto_inventory.md is not what dbt/catalogue_facts.yml and the configuration and code it reads produce")
        if limits != limits_old:
            bad.append("docs/security/limit_inventory.md is not what dbt/catalogue_facts.yml and the constants and the Caddyfile it reads produce")
        bad.extend(f"dbt/models/{path.name} is not what the API routes' x-reads and the pages' calls produce"
                   for path, old, new_exposures in exposures if new_exposures != old)
        bad.extend(f"the description of {r} does not end with {doc_call(r)}" for r in reg["tables"] if not description_refers_to_doc(text, r))
        for b in bad:
            print(b + "; run dbt/catalogue_facts.py --write (a description is edited by hand to end with the doc call)", file=sys.stderr)
        realm = realm_problems(reg)
        for b in realm:
            print(b + "; classify it in dbt/catalogue_facts.yml (identity_provider)", file=sys.stderr)
        rules = [r for r in releases() if r["problem"]]
        for r in rules:
            where = r["inventory"] + (f" ({r['utility']})" if r["utility"] else "")
            print(f"the inventory row {where}: {r['problem']}; its `release` is written by hand in the dbt sources", file=sys.stderr)
        complete = completeness_problems()
        for b in complete:
            print(b + "; point it at a source table of the dbt sources with a loaded_at_query block", file=sys.stderr)
        covered = limit_problems(reg)
        for b in covered:
            print(b + "; list it in dbt/catalogue_facts.yml (limit_inventory, resource_demanding)", file=sys.stderr)
        return 1 if bad or rules or realm or complete or covered else 0
    sys.stdout.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
