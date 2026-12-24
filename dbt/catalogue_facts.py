"""Write the catalogue's source facts into dbt/models/sources.yml as `meta`, from dbt/catalogue_facts.yml.

    python dbt/catalogue_facts.py            # print the file it would produce (nothing is written)
    python dbt/catalogue_facts.py --check    # exit 1 if dbt/models/sources.yml or an exposure file is not what the register, the routes and the pages produce
    python dbt/catalogue_facts.py --write    # rewrite dbt/models/sources.yml, exposures.yml and page_exposures.yml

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
"""
import argparse
import ast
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

PUBLISHED = REPO / "orchestration" / "freshness_published.yaml"
FLOW_SOURCES = REPO / "data" / "flow_sources.yaml"      # its `collection` block holds each utility's terms address (load_published)
TYPED_ELSEWHERE = ("published_through", "checked")      # a fact of the catalogue's record; a copy in the published file is refused


def load_published(path=PUBLISHED, declared=FLOW_SOURCES, catalogue=freshness_rows.CATALOGUE):
    """The record-level `checked` and the utilities' lines. Each line takes its published year (and its own `checked`, if it has one) from
    `config.meta.published_through` of the flow source in `catalogue` (dbt/models/sources.yml), and its `terms` address from `collection.<UTILITY>.terms`
    of `declared` (data/flow_sources.yaml): each is written once, there. A year, a date or a `terms` line in the published file is a second copy, and is
    refused; so is a utility that one of the two files lists and the other does not."""
    data = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    name = pathlib.Path(path).name
    for key in TYPED_ELSEWHERE:
        if key in data:
            raise ValueError(f"`{key}` is typed in {name}; it lives in dbt/models/sources.yml, config.meta.published_through of the flow source")
    checked, years = freshness_rows.published_through(catalogue)        # strict: a missing or malformed year or date is refused there
    if set(years) != set(data["utilities"]):
        raise ValueError(f"the utilities of {name} and of the catalogue's published_through differ: "
                         f"{sorted(set(data['utilities']) ^ set(years))}; every utility has one line in each")
    collection = yaml.safe_load(pathlib.Path(declared).read_text(encoding="utf-8")).get("collection") or {}
    for u, info in data["utilities"].items():
        for key in TYPED_ELSEWHERE:
            if key in info:
                raise ValueError(f"{u}: `{key}` is typed in {name}; it lives in dbt/models/sources.yml, config.meta.published_through.utilities.{u}")
        info.update(years[u])
        if "terms" in info:
            raise ValueError(f"{u}: `terms` is typed in {name}; the address lives in data/flow_sources.yaml, collection.{u}.terms")
        terms = (collection.get(u) or {}).get("terms")
        if terms:
            info["terms"] = terms
        elif "terms_read" in info:
            raise ValueError(f"{u}: terms were read ({info['terms_read']}) but data/flow_sources.yaml has no collection.{u}.terms")
    return checked, data["utilities"]


def load():
    """The register and the published facts: each utility's page and terms, from load_published()."""
    reg = yaml.safe_load(REGISTER.read_text(encoding="utf-8"))
    return reg, {"utilities": load_published()[1]}        # page and terms_read from freshness_published.yaml, terms from data/flow_sources.yaml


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
    `published_through` (whose shape dt/publish/freshness_rows.py reads), and its pages are orchestration/freshness_published.yaml's."""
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
        page = "the ten utilities' pages (orchestration/freshness_published.yaml)" if "utilities" in p else p["page"]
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
TRIGGERS = {"age": "the row's age", "last_request": "the member's last request: none in metadata.access_log within the period"}


def retention_schedule(reg):
    """[(store, record, period, trigger, legal basis, enforced by)] (#1974): each declared table whose `retention` meta carries a period, then
    the register's stores outside dbt (`retention_schedule`), with a realm's period read from the realm beside the ruled one. A table with a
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


def schedule_text(text, reg):
    """docs/security/retention_schedule.md's `text` with the lines between its markers rewritten; refused when a marker is missing."""
    lines = text.split("\n")
    if lines.count(SCHEDULE_BEGIN) != 1 or lines.count(SCHEDULE_END) != 1 or lines.index(SCHEDULE_BEGIN) > lines.index(SCHEDULE_END):
        raise SystemExit(f"{SCHEDULE.name} needs one {SCHEDULE_BEGIN!r} line, then one {SCHEDULE_END!r} line")
    i, j = lines.index(SCHEDULE_BEGIN), lines.index(SCHEDULE_END)
    return "\n".join(lines[: i + 1] + schedule_block(reg) + lines[j:])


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
    if a.write:
        SOURCES.write_text(new, encoding="utf-8", newline="\n")
        DOCS.write_text(docs, encoding="utf-8", newline="\n")
        SCHEDULE.write_text(schedule, encoding="utf-8", newline="\n")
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
        return 1 if bad or rules or realm or complete else 0
    sys.stdout.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
