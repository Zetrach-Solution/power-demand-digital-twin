"""The API's read-only routes as dbt exposures: which declared tables of the publication database each route reads.

Layer: serve. Single source: the dataset definition (decision 0049, row "Dataset definition"), which is dbt; what a route reads is the route's own
`x-reads` declaration (dt/api/app.py, `api.route`), read here from the application itself, never typed a second time. dbt/catalogue_facts.py writes
the result into dbt/models/exposures.yml between its markers (`--write`) and refuses a file that differs from it (`--check`).

A route becomes one exposure of type `application`, owned by the role that owns its route module in governance/policies/roles.yaml, that depends
on the dbt source of each table it declares. A table of `pub` or `metadata` is a dbt source declared as served from the publication database (no
dbt model is built there: models build in dbt_dev and dbt_prod only). A route that reads a table dbt does not declare gets no exposure: the block
names it in a comment, with the tables missing, and it gains its exposure once those tables are declared. What only the internal view reads
(`x-reads-internal`, schema pub_internal) and the generated files a route reads (`x-reads-files`) are named in the exposure's meta, `reads_internal`
and `reads_files`, and are no dbt source: pub_internal is readable by the internal API role alone (db/pub/grants.yml), and C43 holds dbt to schema
pub of the publication database. A route that reads files and no table gets an exposure with no `depends_on`. Reads files and builds the
application with a store that is never called; touches no database.

The web pages are exposures too, in dbt/models/page_exposures.yml (block `web-pages`): each page of web/src/pages, of type `dashboard`, depends on
the sources its routes read; which routes a page calls is read from its code (page_routes, below).
That reading is an in-house regex reader; the mainstream equivalent is a TypeScript AST or a bundler's module graph (the TypeScript compiler API, a
Vite or Rollup module graph), not used here because dbt's Python side has no TypeScript toolchain, and the reader stops on anything it cannot follow.
"""

import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
EXPOSURES = HERE / "models" / "exposures.yml"
BLOCK = "api-routes"  # the name on the one marked block of exposures.yml
PUB = "pgdt_pub"  # the publication database, as the published source files and C43's tests/unit/c43_repository.py name it
# Every file that declares sources. A check that read only one of them would be blind to the other (#1585), so both are named here and a test
# fails if a third file of sources appears under models/ without being added.
SOURCE_FILES = ("sources.yml", "sources_inputs.yml")
# The published datasets (decision 0049): one file per dataset under models/published, each a source in schema pub of the publication database.
# dbt never connects there and no model reads them.
PUBLISHED_DIR = "published"


def source_documents(dbt_dir=HERE):
    """(label, parsed YAML) for every file that declares sources: the two files above and each file of models/published."""
    import yaml

    models = pathlib.Path(dbt_dir) / "models"
    paths = [models / name for name in SOURCE_FILES] + sorted((models / PUBLISHED_DIR).glob("*.yml"))
    return [(p.relative_to(models).as_posix(), yaml.safe_load(p.read_text(encoding="utf-8"))) for p in paths]


def routes():
    """(path, module file, reads, internal reads, files) of every served route that declares a table or a file it reads, in the application's
    route order."""
    sys.path.insert(0, str(REPO))
    from dt.api import app as api

    out = []
    for r in api.create_app(object()).routes:
        extra = getattr(r, "openapi_extra", None) or {}
        reads, files = (
            list(extra.get(api.READS_KEY) or []),
            list(extra.get(api.READS_FILES_KEY) or []),
        )
        if reads or files:
            module = r.endpoint.__module__.replace(".", "/") + ".py"
            out.append(
                (r.path, module, reads, list(extra.get(api.READS_INTERNAL_KEY) or []), files)
            )
    return out


def _more(entry):
    """The internal reads and the files of a routes() entry; an entry of three (path, module, reads) has neither."""
    return (list(entry[3]) if len(entry) > 3 else []), (list(entry[4]) if len(entry) > 4 else [])


def _meta_more(internal, files):
    """The meta keys for what is no dbt source: names only, and only when there are some."""
    return (f", reads_internal: [{', '.join(internal)}]" if internal else "") + (
        f", reads_files: [{', '.join(_q(f) for f in files)}]" if files else ""
    )


def declared(dbt_dir=HERE):
    """{"schema.table": [(source name, table name), ...]} of every table dbt declares as served from the publication database. One table may be
    several sources: pub.station_series holds three datasets, each declared under its own name."""
    out = {}
    for _, doc in source_documents(dbt_dir):
        for s in doc.get("sources") or []:
            if s["name"] != PUB and (s.get("meta") or {}).get("served_from") != PUB:
                continue
            for t in s.get("tables") or []:
                out.setdefault(
                    f"{s.get('schema') or s['name']}.{t.get('identifier') or t['name']}", []
                ).append((s["name"], t["name"]))
    return out


def owner(module):
    """The role that owns a route module, from governance/policies/roles.yaml."""
    sys.path.insert(0, str(REPO))
    from governance import policy

    found = policy.resolve(module)
    if found is None:
        raise SystemExit(f"{module} has no owner in governance/policies/roles.yaml")
    return found["owner"]


def contract_path(path):
    return path.replace("{key:path}", "{key}")


def name_of(path):
    """The exposure's name: the contract path in letters, digits and underscores, as dbt requires."""
    return "api_" + re.sub(r"[^a-z0-9]+", "_", contract_path(path).lower()).strip("_")


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def render(served, tables, owner_of=owner, indent=0):
    """The lines of the block (without the markers): `served` as routes() gives it, `tables` as declared() gives it."""
    pad = " " * indent
    made, left, names = [], [], set()
    for entry in served:
        path, module, reads = entry[:3]
        missing = [t for t in reads if t not in tables]
        if missing:
            left.append(
                f"{pad}# left out: GET {contract_path(path)} reads {', '.join(missing)}, which dbt does not declare"
            )
            continue
        name = name_of(path)
        if name in names:
            raise SystemExit(f"two routes give the exposure name {name}")
        names.add(name)
        made.append(f"{pad}  - name: {name}")
        made.append(f"{pad}    label: {_q('GET ' + contract_path(path))}")
        made.append(f"{pad}    type: application")
        made.append(
            f"{pad}    description: {_q(f'The read-only API route GET {contract_path(path)}, declared in {module}. Generated from its x-reads.')}"
        )
        made.append(f"{pad}    owner: {{name: {owner_of(module)}}}")
        made.append(
            f"{pad}    meta: {{route: {_q(path)}, reads: [{', '.join(reads)}]{_meta_more(*_more(entry))}}}"
        )
        made.extend([f"{pad}    depends_on:"] if reads else [])
        made.extend(
            f"{pad}      - \"source('{s}', '{t}')\"" for table in reads for s, t in tables[table]
        )
    return ([f"{pad}exposures:"] + made if made else [f"{pad}exposures: []"]) + left


# The web pages as exposures. What a page reads is derived from its code, never declared beside it: the page module and every module of web/src
# it imports, followed through imports, reach the data layer either directly (`gridData.getX`) or through a hook of web/src/data/hooks.ts
# (`useX(`); each data method is one method of the API client (web/src/data/api.ts), whose `client.GET("/v1/...")` or `raw(baseUrl, fetchImpl,
# "/v1/...")` names the route. The data layer is read only through those two maps, so a page is charged with the hooks it calls, not with every
# hook of the shared file. A module counts whole: a hook called anywhere in an imported module is charged to the page. What the reading cannot
# follow (an import that names no module, gridData used other than as `gridData.getX`, an unknown method, a hook imported under another name, a
# route called outside a method of the client) stops the run rather than giving a shorter list.
WEB = REPO / "web" / "src"
PAGE_EXPOSURES = HERE / "models" / "page_exposures.yml"
PAGE_BLOCK = "web-pages"  # the name on the one marked block of page_exposures.yml
IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*|^\s*import\s+)["']([^"']+)["']""", re.M)
NAMED_IMPORT = re.compile(r"""\bimport\s+(?:type\s+)?\{([^}]*)\}\s*from\s*["']([^"']+)["']""")
COMMENT = re.compile(r"/\*.*?\*/|^\s*//[^\n]*", re.S | re.M)
CLIENT_CALL = re.compile(r'client\.GET\(\s*"([^"]+)"|\braw\(\s*baseUrl,\s*fetchImpl,\s*"([^"]+)"')
# Every method of the client, a write too: `submitScenario` posts a run and reads no route, so it is a known method with no GET route, never an unknown one.
METHOD = re.compile(r"^    (\w+): async(.*?)(?=^    \w+: async|^  \};)", re.M | re.S)


def _code(path):
    return COMMENT.sub("", path.read_text(encoding="utf-8"))


def _resolve(src, importer, spec):
    """The module of web/src an import names; None for a package or a file that is not code (a style sheet, a ?raw asset)."""
    spec = spec.split("?")[0]
    if spec.startswith("@/"):
        base = src / spec[2:]
    elif spec.startswith("."):
        base = importer.parent / spec
    else:
        return None
    for c in (
        base,
        base.with_name(base.name + ".ts"),
        base.with_name(base.name + ".tsx"),
        base / "index.ts",
        base / "index.tsx",
    ):
        if c.is_file():
            return c.resolve() if c.suffix in (".ts", ".tsx") else None
    raise SystemExit(
        f"{importer.relative_to(src).as_posix()} imports {spec}, which names no module"
    )


def client_methods(src=WEB):
    """{data method: [route path in the contract's form]} from the API client."""
    text = _code(src / "data" / "api.ts")
    blocks = {m[1]: m[2] for m in METHOD.finditer(text)}
    if len(CLIENT_CALL.findall(text)) != sum(len(CLIENT_CALL.findall(b)) for b in blocks.values()):
        raise SystemExit("web/src/data/api.ts calls a route outside a method of the client")
    return {name: sorted({a or b for a, b in CLIENT_CALL.findall(b)}) for name, b in blocks.items()}


def hook_methods(src=WEB):
    """{hook of web/src/data/hooks.ts: the data methods it calls, followed through the other hooks it calls}."""
    text = _code(src / "data" / "hooks.ts")
    body = {
        m[1]: m[2]
        for m in re.finditer(
            r"^export (?:const|function) (use\w+)(.*?)(?=^export |\Z)", text, re.M | re.S
        )
    }

    def of(hook, seen):
        found = set(re.findall(r"\bgridData\.(\w+)", body[hook]))
        for h in set(re.findall(r"\b(use\w+)\(", body[hook])) & set(body) - seen - {hook}:
            found |= of(h, seen | {hook})
        return found

    return {h: of(h, frozenset()) for h in body}


def page_routes(src=WEB):
    """[(page module, the routes its code calls)] for each page of web/src/pages: a module named like a component, as conventions.test.ts counts them."""
    src = pathlib.Path(src).resolve()
    data = src / "data"
    methods, hooks = client_methods(src), hook_methods(src)
    out = []
    for page in sorted(
        (p for p in (src / "pages").glob("*.tsx") if re.fullmatch(r"[A-Z]\w*\.tsx", p.name)),
        key=lambda p: p.name,
    ):
        seen, todo, called = set(), [page.resolve()], set()
        while todo:
            f = todo.pop()
            if f in seen or f.parent == data:
                continue
            seen.add(f)
            text = _code(f)
            todo.extend(r for r in (_resolve(src, f, s) for s in IMPORT.findall(text)) if r)
            for names, spec in NAMED_IMPORT.findall(text):
                if _resolve(src, f, spec) == data / "hooks.ts" and re.search(r"\bas\b", names):
                    raise SystemExit(
                        f"{f.relative_to(src).as_posix()} imports a hook under another name"
                    )
            if re.search(r"\bgridData\b(?!\.\w)", NAMED_IMPORT.sub("", text)):
                raise SystemExit(
                    f"{f.relative_to(src).as_posix()} uses gridData other than as gridData.<method>"
                )
            called |= set(re.findall(r"\bgridData\.(\w+)", text))
            called |= {m for h in re.findall(r"\b(use\w+)\(", text) if h in hooks for m in hooks[h]}
        if called - set(methods):
            raise SystemExit(
                f"{page.name} calls {', '.join(sorted(called - set(methods)))}, which the API client does not define"
            )
        out.append((f"web/src/pages/{page.name}", sorted({r for m in called for r in methods[m]})))
    return out


def page_name(module):
    """The exposure's name: the page module's name in lower case with underscores, as dbt requires."""
    return "page_" + re.sub(r"(?<!^)(?=[A-Z])", "_", pathlib.PurePosixPath(module).stem).lower()


def render_pages(pages, served, tables, owner_of=owner, indent=0):
    """The lines of the page block (without the markers): `pages` as page_routes() gives it, `served` and `tables` as for render(). A page that
    calls at least one route, each with an exposure, gets an exposure of type `dashboard` that depends on the sources of every table those routes
    read; any other page is named in a comment."""
    pad = " " * indent
    reads = {contract_path(e[0]): e[2] for e in served if all(t in tables for t in e[2])}
    more = {contract_path(e[0]): _more(e) for e in served}
    made, left = [], []
    for module, called in pages:
        missing = [r for r in called if r not in reads]
        if not called or missing:
            left.append(
                f"{pad}# left out: {module}: "
                + (f"no exposure for GET {', GET '.join(missing)}" if missing else "calls no route")
            )
            continue
        read = list(dict.fromkeys(t for r in called for t in reads[r]))
        internal = list(dict.fromkeys(t for r in called for t in more[r][0]))
        files = list(dict.fromkeys(f for r in called for f in more[r][1]))
        made.append(f"{pad}  - name: {page_name(module)}")
        made.append(f"{pad}    label: {_q('Page ' + pathlib.PurePosixPath(module).stem)}")
        made.append(f"{pad}    type: dashboard")
        made.append(
            f"{pad}    description: {_q(f'The web page {module}. Generated from the API routes its code calls and their x-reads.')}"
        )
        made.append(f"{pad}    owner: {{name: {owner_of(module)}}}")
        made.append(
            f"{pad}    meta: {{page: {_q(module)}, routes: [{', '.join(_q(r) for r in called)}], reads: [{', '.join(read)}]{_meta_more(internal, files)}}}"
        )
        made.extend([f"{pad}    depends_on:"] if read else [])
        made.extend(
            f"{pad}      - \"source('{s}', '{t}')\"" for table in read for s, t in tables[table]
        )
    return ([f"{pad}exposures:"] + made if made else [f"{pad}exposures: []"]) + left
