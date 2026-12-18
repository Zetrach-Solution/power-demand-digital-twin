"""The architecture model (docs/architecture/model.yaml) against the code, and the committed views against the model.

The C4 views in docs/architecture/diagrams/ are drawn by make_diagrams.py from one model. These tests hold that model to what defines the
running system, so a view cannot drift from it silently:

  * every container and published port of the compose files that define the stacks (docker-compose.yml, conf/gateway/compose*.yaml and
    orchestration/lineage/docker-compose.yml, with the identity env files of conf/gateway/env/) is a deployment instance of the model, and
    the reverse; a compose file or identity that is deliberately not drawn is listed under `not_drawn` with its reason;
  * every Healthchecks check of infra/terraform/healthchecks/main.tf belongs to a host job class of the model, and the reverse;
  * every decision status the title blocks cite is what the decision record says;
  * the views listed in diagrams/README.md are the model's views and the generator's, each with its .drawio, .svg and .png;
  * every element and relation of the model is drawn somewhere, and every committed .drawio and .svg equals a fresh render of the model;
  * every concern of the registry (`concerns`) names a canonical mechanism, and every path it names exists; the compose files of the stack
    concern are the ones the deployment names. The concern hooks of .pre-commit-config.yaml hold the rest of the tree to the
    registry (tests/unit/test_concern_hooks.py).

File-only: nothing here starts Docker, renders a PNG or writes a file.
"""
import html
import importlib.util
import pathlib
import re
import xml.etree.ElementTree as ET

import healthchecks_tf
import pytest
import yaml

from dt import paths

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCH =ROOT / "docs" / "architecture"
DIAGRAMS = ARCH / "diagrams"
MODEL = yaml.safe_load((ARCH / "model.yaml").read_text(encoding="utf-8"))
INSTANCES = MODEL["deployment"]["instances"]
NOT_DRAWN = MODEL["deployment"]["not_drawn"]
COMPOSE_FILES = sorted(["docker-compose.yml", "orchestration/lineage/docker-compose.yml"]
                       + [p.relative_to(ROOT).as_posix() for p in (ROOT / "conf" / "gateway").glob("compose*.yaml")])
ENV_FILES = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "conf" / "gateway" / "env").glob("*.env"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def md():
    return _load("pgdt_make_diagrams", DIAGRAMS / "make_diagrams.py")


@pytest.fixture(scope="module")
def views(md):
    out = {}
    for fn in md.ALL:
        d = fn()
        out[d.name] = d
    return out


# ---------------------------------------------------------------- compose files and identities
def _env(path):
    out = {}
    for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])((?:[^{}]|\$\{[^}]*\})*))?\}")


def _resolve(text, env):
    """(value, the names whose default was used, unresolved): compose's ${VAR}, ${VAR:-default}, ${VAR-default} and ${VAR:?message}."""
    defaulted, unresolved = set(), False

    def sub(m):
        nonlocal unresolved
        name, op, arg = m.group(1), m.group(2), m.group(3)
        if name in env and (env[name] != "" or op not in (":-", ":?")):
            return env[name]
        if op in (":-", "-"):
            defaulted.add(name)
            v, d, u = _resolve(arg, env)
            defaulted.update(d)
            unresolved = unresolved or u
            return v
        unresolved = True
        return "<" + name + ">"
    return _VAR.sub(sub, str(text)), defaulted, unresolved


def _split_top(text):
    """split a port entry on the colons that are not inside ${...}: ${BIND:-127.0.0.1}:${PORT:-8443}:8443 has three parts."""
    parts, cur, depth, i = [], "", 0, 0
    while i < len(text):
        if text.startswith("${", i):
            depth += 1
            cur += "${"
            i += 2
            continue
        ch = text[i]
        if ch == "}" and depth:
            depth -= 1
        if ch == ":" and not depth:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    return parts + [cur]


def _published(service, env):
    """[(address, host port, address came from a compose default)] for one compose service."""
    out = []
    for p in service.get("ports", []):
        if isinstance(p, dict):
            addr, addr_default, _ = _resolve(p.get("host_ip", "0.0.0.0"), env)
            port, _, _ = _resolve(p["published"], env)
            out.append((addr, port, bool(addr_default)))
            continue
        parts = _split_top(str(p))
        if len(parts) == 1:
            continue                        # a container port only: published on a random host port, nothing to draw
        addr_raw = ":".join(parts[:-2]) if len(parts) > 2 else "0.0.0.0"
        addr, addr_default, _ = _resolve(addr_raw, env)
        port, _, unresolved = _resolve(parts[-2], env)
        assert not unresolved, f"a published port of {service.get('image')} cannot be resolved: {p}"
        out.append((addr, port, bool(addr_default)))
    return out


def _compose(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def _drawn_stacks():
    """{(compose, env or None): [instance ids]}"""
    out = {}
    for iid, inst in INSTANCES.items():
        by = inst.get("defined_by", {})
        if "compose" in by:
            out.setdefault((by["compose"], by.get("env")), []).append(iid)
    return out


def test_the_model_has_no_empty_value():
    # A comma inside an unquoted flow-mapping value splits it into a second key with no value; the text then silently loses its tail.
    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                assert v is not None, f"model.yaml {path}/{k} has no value (an unquoted comma in a {{...}} value?)"
                walk(v, f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}/{i}")
    walk(MODEL, "")


def test_every_compose_file_and_identity_is_drawn_or_listed_as_not_drawn():
    drawn = _drawn_stacks()
    for entry in NOT_DRAWN:
        assert entry.get("reason", "").strip(), f"not_drawn entry {entry} has no reason"
    composes_drawn = {c for c, _ in drawn}
    composes_listed = {e["compose"] for e in NOT_DRAWN if "compose" in e}
    envs_drawn = {e for _, e in drawn if e}
    envs_listed = {e for entry in NOT_DRAWN for e in entry.get("envs", [])}
    for path in composes_drawn | composes_listed | envs_drawn | envs_listed:
        assert (ROOT / path).is_file(), f"model.yaml names {path}, which does not exist"
    assert not composes_drawn & composes_listed, "a compose file is both drawn and listed as not drawn"
    assert not envs_drawn & envs_listed, "an identity is both drawn and listed as not drawn"
    missing = [c for c in COMPOSE_FILES if c not in composes_drawn | composes_listed]
    assert not missing, f"compose files that no deployment instance draws and not_drawn does not list: {missing}"
    missing = [e for e in ENV_FILES if e not in envs_drawn | envs_listed]
    assert not missing, f"identities that no deployment instance draws and not_drawn does not list: {missing}"


@pytest.mark.parametrize("stack", sorted(_drawn_stacks(), key=str), ids=lambda s: f"{s[0]}+{s[1]}")
def test_each_drawn_stack_has_the_services_and_ports_of_its_compose_file(stack):
    compose_path, env_path = stack
    services = _compose(compose_path)["services"]
    env = _env(env_path) if env_path else {}
    iids = _drawn_stacks()[stack]
    named = [s for iid in iids for s in INSTANCES[iid]["defined_by"]["services"]]
    assert len(named) == len(set(named)), f"{stack}: a service is drawn by two instances"
    assert set(named) == set(services), (f"{stack}: in the compose file, not drawn: {sorted(set(services) - set(named))}; "
                                         f"drawn, not in the compose file: {sorted(set(named) - set(services))}")
    for iid in iids:
        inst = INSTANCES[iid]
        got = [b for s in inst["defined_by"]["services"] for b in _published(services[s], env)]
        want = [b.rsplit(":", 1) for b in inst.get("binds", [])]
        assert sorted(p for _, p, _ in got) == sorted(p for _, p in want), (
            f"{iid}: the compose file publishes ports {sorted(p for _, p, _ in got)}, the model draws {sorted(p for _, p in want)}")
        addr_of = {p: a for a, p in want}
        for addr, port, from_default in got:
            if from_default and inst.get("bind_set_outside_git"):
                continue                    # the address is set in a file outside the repository; the model says which
            assert addr_of[port] == addr, f"{iid}: port {port} is bound to {addr} by the compose file, the model draws {addr_of[port]}"


def test_every_instance_names_model_containers_and_a_node():
    nodes = MODEL["deployment"]["nodes"]
    for iid, inst in INSTANCES.items():
        assert inst.get("node") in nodes, f"{iid}: node {inst.get('node')} is not a deployment node of the model"
        for c in inst.get("containers", []):
            assert c in MODEL["containers"], f"{iid}: {c} is not a container of the model"
        by = inst.get("defined_by")
        if by is not None:
            assert ("compose" in by) != ("outside" in by), f"{iid}: defined_by names a compose file or `outside`, exactly one"
        for b in inst.get("binds", []):
            placeholder = re.fullmatch(r"\$\{([A-Z][A-Z0-9_]*)\}:\d+", b)
            if placeholder:             # an address the repository does not write: the host setting that gives it, where the bind is set outside git
                assert inst.get("bind_set_outside_git") and placeholder.group(1) in paths.names(), f"{iid}: bind {b} names no host setting"
                assert placeholder.group(1) in MODEL["deployment"].get("bind_labels", {}), f"{iid}: bind {b} has no label to draw"
                continue
            assert re.fullmatch(r"[0-9.]+:\d+", b), f"{iid}: bind {b} is not address:port"


# ---------------------------------------------------------------- host jobs and decisions
def test_host_job_classes_cover_every_healthchecks_check():
    checks = healthchecks_tf.checks()
    named = [c for job in MODEL["host_jobs"].values() for c in job.get("checks", [])]
    assert len(named) == len(set(named)), "a check belongs to two host job classes"
    assert set(named) == set(checks), (f"checks with no host job class: {sorted(set(checks) - set(named))}; "
                                       f"classes naming a check that does not exist: {sorted(set(named) - set(checks))}")


def test_decision_statuses_are_what_the_records_say():
    for did, dec in MODEL["decisions"].items():
        if dec.get("standing_order"):
            continue
        records = list((ROOT / "docs" / "decisions").glob(f"{did}-*.md"))
        assert len(records) == 1, f"decision {did}: {len(records)} records"
        line = next(ln for ln in records[0].read_text(encoding="utf-8").splitlines() if ln.startswith("- Status:"))
        status = line.split(":", 1)[1].strip().lower()
        if dec["status"] == "accepted":
            # "accepted", "accepted; amended by ...", or "... accepted when the pull request that carries it merges": the record is on main,
            # so that pull request has merged.
            assert status.startswith("accepted") or "accepted when the pull request" in status or \
                "accepted when this pull request merges" in status, f"decision {did}: the model says accepted, the record says {status!r}"
            assert not status.startswith(("superseded", "withdrawn", "rejected")), f"decision {did}: {status!r}"
        else:
            assert status.startswith(dec["status"]), f"decision {did}: the model says {dec['status']}, the record says {status!r}"


def test_every_target_change_is_a_known_kind_decided_by_a_record_in_the_model():
    # The target views draw an element's or a relation's to_be.change (new, changes, retires) and a chip per record in to_be.decisions, coloured
    # by that record's status in the model. Something new is not running today. What retires may be a target never built (Celery for async_jobs).
    found = 0
    for sec in ("containers", "components", "relations"):
        for key, obj in MODEL[sec].items():
            to_be = obj.get("to_be") or {}
            if "change" not in to_be and "decisions" not in to_be:
                continue
            found += 1
            change = to_be.get("change")
            assert change in ("new", "changes", "retires"), f"{sec}/{key}: to_be.change is {change!r}"
            for did in to_be.get("decisions", []):
                assert did in MODEL["decisions"], f"{sec}/{key}: decision {did} is not in the model's decisions"
            if change == "new":
                assert obj.get("status", "running") in ("planned", "parked"), f"{sec}/{key} is new but {obj.get('status')} today"
    assert found, "no element or relation of the model carries a target change"
    for name, view in MODEL["views"].items():
        for did in view.get("decisions", []):
            assert did in MODEL["decisions"], f"view {name} cites decision {did}, which the model does not hold"


# ---------------------------------------------------------------- the concern registry (its hooks hold the tree to it: test_concern_hooks.py)
CONCERNS = MODEL["concerns"]


def _paths(concern, field):
    return [e if isinstance(e, str) else e["path"] for e in concern.get(field) or []]


@pytest.mark.parametrize("cid", sorted(CONCERNS))
def test_every_concern_names_a_canonical_mechanism_that_exists(cid):
    c = CONCERNS[cid]
    assert c.get("description") and c.get("owns") and c.get("check") in ("auto", "manual"), f"{cid}: description, owns and check (auto or manual)"
    canonical = _paths(c, "canonical")
    assert canonical or c["check"] == "manual", f"{cid}: no canonical mechanism (only a manual concern may be empty)"
    for p in canonical + _paths(c, "allow"):
        target = ROOT / p
        assert (target.is_dir() and any(target.iterdir())) if p.endswith("/") else target.is_file(), f"{cid}: {p} does not exist"


RINGS = ("adopt", "trial", "assess", "hold")


@pytest.mark.parametrize("cid", sorted(CONCERNS))
def test_every_concern_has_a_target_and_every_file_it_replaces_exists(cid):
    t = CONCERNS[cid].get("target")
    assert isinstance(t, dict), f"{cid}: no target block (decision 0059)"
    assert str(t.get("tool") or "").strip() and str(t.get("row") or "").strip(), f"{cid}: target needs a tool and a row"
    assert t.get("ring") in RINGS, f"{cid}: ring is {t.get('ring')!r}, not one of {RINGS}"
    replaces = t.get("replaces")
    assert replaces == "none" or (isinstance(replaces, list) and replaces), f"{cid}: replaces is a list of files, or `none`"
    for p in [] if replaces == "none" else replaces:
        target = ROOT / p
        assert target.is_dir() if p.endswith("/") else target.is_file(), (
            f"{cid}: target.replaces names {p}, which is not in the tree; a retired file leaves the list in the change that deletes it")


def test_the_telemetry_concern_names_the_metrics_stores_configuration_and_says_it_has_landed():
    """E28 slice 1 (#482): conf/observability/ joins the canonical entries under decision 0058, and `owns` no longer calls it a later slice."""
    c = CONCERNS["telemetry"]
    assert {"path": "conf/observability/", "decision": "0058"} in c["canonical"]
    assert "later slice" not in c["owns"] and "conf/observability/" in c["owns"]
    for unit in ("pgdt-prometheus", "pgdt-otelcol", "pgdt-grafana"):
        assert unit in c["owns"], unit


def test_the_stack_concern_lists_exactly_the_compose_files_the_deployment_names():
    c = CONCERNS["stack_definitions"]
    named = {inst["defined_by"]["compose"] for inst in INSTANCES.values() if "compose" in inst.get("defined_by", {})}
    named |= {e["compose"] for e in NOT_DRAWN if "compose" in e}
    assert set(_paths(c, "canonical") + _paths(c, "allow")) == named, "the compose files of concerns.stack_definitions and of the deployment differ"


# ---------------------------------------------------------------- the views
def test_the_readme_lists_the_model_views_and_the_generator_draws_them(md):
    readme = (DIAGRAMS / "README.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\| `([a-z0-9_]+)` \|", readme, flags=re.M)
    assert listed == list(MODEL["views"]), f"README lists {listed}, model.yaml has {list(MODEL['views'])}"
    assert sorted(fn().name for fn in md.ALL) == sorted(listed)
    for name in listed:
        for ext in (".drawio", ".svg", ".png"):
            assert (DIAGRAMS / (name + ext)).is_file(), f"{name}{ext} is missing"


def test_every_model_element_and_relation_is_drawn(views):
    drawn = {getattr(it, "model", None) for d in views.values() for it in d.items}
    rels = {getattr(e, "rid", None) for d in views.values() for e in d.edges}
    for sec in ("people", "systems", "containers", "components", "infrastructure", "environments"):
        missing = sorted(set(MODEL[sec]) - drawn)
        assert not missing, f"model.yaml {sec} that no view draws: {missing}"
    missing = sorted(set(INSTANCES) - drawn)
    assert not missing, f"deployment instances that no view draws: {missing}"
    missing = sorted(set(MODEL["relations"]) - rels)
    assert not missing, f"relations that no view draws: {missing}"


# Cells that make_diagrams.py sizes to their measured label: chip() keeps the left edge where the layout puts it and tech() the right edge, and the
# width is the label's width in the layout font plus padding. On a host without Arial (Linux: DejaVu Sans) that width, and for tech() the left edge
# with it, follows the fallback font; the anchored edge, the y and the height do not.
_SIZED_TO_LABEL = {"chip": "left", "tech": "right"}


def _cells(xml_text):
    """the cells of a .drawio file with the font-dependent parts taken out: a label's text without its line breaks, no geometry for text cells
    (their width follows the measured text), and for a cell sized to its label only its anchored edge, its y and its height."""
    out = {}
    for c in ET.fromstring(xml_text.split("\n", 1)[1]).iter("mxCell"):
        value = re.sub(r"<[^>]+>", " ", html.unescape(c.get("value", "")))
        value = " ".join(html.unescape(value).split())
        geo = c.find("mxGeometry")
        g = None
        anchor = _SIZED_TO_LABEL.get(re.sub(r"\d+$", "", c.get("id") or ""))
        if geo is not None and anchor:
            x, w = float(geo.get("x")), float(geo.get("width"))
            g = (anchor, round(x if anchor == "left" else x + w, 6), geo.get("y"), geo.get("height"))
        elif geo is not None and not (c.get("style") or "").startswith("text;"):
            g = tuple(geo.get(k) for k in ("x", "y", "width", "height"))
        out[c.get("id")] = (value, c.get("source"), c.get("target"), c.get("vertex"), c.get("edge"), g)
    return out


def test_every_committed_view_is_a_render_of_the_model(md, views):
    for name, d in views.items():
        committed = (DIAGRAMS / f"{name}.drawio").read_text(encoding="utf-8")
        fresh = md.to_drawio(d)
        a, b = _cells(committed), _cells(fresh)
        assert a.keys() == b.keys(), f"{name}.drawio: cells differ from a fresh render; run make_diagrams.py --png"
        diff = [k for k in a if a[k] != b[k]]
        assert not diff, f"{name}.drawio differs from a fresh render of model.yaml in {diff[:5]}; run make_diagrams.py --png"


def test_the_comparison_does_not_depend_on_the_hosts_font(md, monkeypatch):
    """the check above, with every label measured in Pillow's bundled face instead of the layout font: a comparison that holds here holds on a
    host that has only a fallback face, so a new font-dependent cell is found on Windows, not first on Linux."""
    from PIL import ImageFont
    monkeypatch.setitem(md._F, False, ImageFont.load_default(size=200))
    monkeypatch.setitem(md._F, True, ImageFont.load_default(size=200))
    for fn in md.ALL:
        d = fn()
        a, b = _cells((DIAGRAMS / f"{d.name}.drawio").read_text(encoding="utf-8")), _cells(md.to_drawio(d))
        assert a.keys() == b.keys() and not [k for k in a if a[k] != b[k]], f"{d.name}: the comparison depends on the font"


@pytest.mark.parametrize("kind, attr", [("chip", "x"), ("chip", "y"), ("tech", "width"), ("tech", "height")])
def test_a_label_sized_cell_that_moves_or_grows_off_its_anchor_is_still_a_difference(kind, attr):
    text = (DIAGRAMS / "c4_deployment.drawio").read_text(encoding="utf-8")
    cid = next(k for k in _cells(text) if re.fullmatch(kind + r"\d+", k))
    m = re.search(rf'<mxCell id="{cid}"[^>]*>\s*<mxGeometry [^>]*{attr}="([^"]+)"', text)
    moved = text[:m.start(1)] + str(float(m.group(1)) + 10) + text[m.end(1):]
    assert _cells(moved)[cid] != _cells(text)[cid]


def test_with_the_layout_font_the_committed_files_equal_a_fresh_render_byte_for_byte(md, views):
    if md._F[False].getname()[0] != "Arial":
        pytest.skip("the layout is measured with Arial; this host does not have it")
    for name, d in views.items():
        warn, _ = d.lint()
        assert not warn, f"{name}: layout warnings {warn}"
        assert (DIAGRAMS / f"{name}.drawio").read_text(encoding="utf-8") == md.to_drawio(d), f"{name}.drawio: run make_diagrams.py --png"
        assert (DIAGRAMS / f"{name}.svg").read_text(encoding="utf-8") == md.to_svg(d), f"{name}.svg: run make_diagrams.py --png"
