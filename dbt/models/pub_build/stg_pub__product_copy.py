"""The copy files (docs/product/copy/*.md) as pub.product_copy's rows (#1483, epic #1395): (key, lang, text) for every row the disclosure rules let out,
and the four reserved rows of the copy order and its commit. A table of the pub target's in-memory catalog (database memory): nothing of it reaches
pgdt_pub; pub_product_copy serves it for the run.

The rule is not restated here: the one reader, dt/publish/product_text.py (published_rows, meta_rows, copy_order), is loaded by file path with the
disclosure lists of dt/core/disclosure_rules.py, as dbt's lock has neither numpy nor the dt package. A stop of the reader raises, so `dbt build` fails
at this stage with the reader's message and nothing is written. The folder is var pub_target.copy_dir, handed over as the config value copy_dir
(pub_build.yml), relative to dbt/, where every dbt command runs."""

import importlib.util
import pathlib
import sys


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass looks its module up by name
    spec.loader.exec_module(module)
    return module


def rows(copy_dir, repo=None, order=None):
    """[(key, lang, text)]: the published rows and the four reserved ones, in byte order of key then language. `repo` is the checkout whose two
    modules are loaded (by default the one that holds copy_dir), `order` the (order, commit) of the copy (by default copy_order's, read from git)."""
    copy_dir = pathlib.Path(copy_dir).resolve()
    repo = pathlib.Path(repo) if repo else copy_dir.parents[2]
    rules = _module("pgdt_disclosure_rules", repo / "dt" / "core" / "disclosure_rules.py")
    text = _module("pgdt_product_text", repo / "dt" / "publish" / "product_text.py")
    published, _held = text.published_rows(copy_dir, rules)
    order, commit = order or text.copy_order(copy_dir)
    every = published + text.meta_rows(order, commit, rules)
    return sorted(((r["key"], r["lang"], r["text"]) for r in every), key=lambda r: (r[0].encode("utf-8"), r[1]))


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    session.execute("create or replace temp table stg_pub__product_copy_rows (key varchar, lang varchar, text varchar)")
    session.executemany("insert into stg_pub__product_copy_rows values (?, ?, ?)", rows(dbt.config.get("copy_dir")))
    return session.table("stg_pub__product_copy_rows")
