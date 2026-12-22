"""The product copy as the web build carries it, read from this tree's docs/product/copy by the one reader's rule (issue #323).

    python web/scripts/bundle_rows.py              # one JSON on stdout: {"published": [...], "held": [...], "loaderHeld": n}
    python web/scripts/bundle_rows.py --texts      # {name: file text} as JSON on stdin; {name: {"en": {key: text}, "ja": {key: text}}} on stdout

`published` is exactly what dt/publish/product_text.py published_rows() gives pub.product_copy (dbt's stg_pub__product_text): the rows dt/core/disclosure_rules.py
copy_class() calls "published", after the reader's stops (a copy file in neither stem list, a held-back or confirmed row no file has, an unconfirmed risk word, an empty text, a text calling the site an internal preview).
Wherever the reader stops, this stops with the reader's message and a non-zero exit, so the build stops. Nothing here restates the rule: it calls published_rows().

`held` is every row copy_class() calls "held", read from the same files (dt/publish/product_text.py nested_all), for the held-back scan of the production
bundle (web/scripts/heldBackInBundle.ts). It never enters the bundle. `loaderHeld` is the count published_rows() reports; the two counts must agree, or this stops.

`--texts` reads copy files that are not in this tree, such as the pinned commits web/scripts/strings-from-docs.mjs serves, each through product_text.parse(), the
reader's own rule (issue #231; backlog row 38). Every file the reader stops on is named, with the reader's message, and the exit is non-zero.

Texts are the files' own: placeholders ({kn:path}, {built}, {run} ...) stay unresolved and are filled at run time.
"""

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from dt.core import disclosure_rules as rules  # noqa: E402
from dt.publish import product_text  # noqa: E402


def parse_texts(texts):
    """{name: {"en": {key: text}, "ja": {key: text}}} for {name: file text}, each read by product_text.parse(); stops naming every file the reader stops on."""
    out, stops = {}, []
    for name, text in texts.items():
        try:
            out[name] = product_text.parse(text, name).nested()
        except product_text.CopyError as e:
            stops.append(str(e))
    if stops:
        sys.exit("\n".join(stops))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--copy-dir", default=str(ROOT / "docs" / "product" / "copy"), help="the copy files (default: this tree's docs/product/copy); another folder is for the tests only")
    ap.add_argument("--texts", action="store_true", help="read {name: file text} as JSON on stdin and write each file's rows, as the reader parses them")
    args = ap.parse_args(argv)
    if args.texts:
        rows = parse_texts(json.loads(sys.stdin.buffer.read().decode("utf-8")))
        sys.stdout.buffer.write(json.dumps(rows, ensure_ascii=False).encode("utf-8"))
        return 0
    copy_dir = args.copy_dir
    published, loader_held = product_text.published_rows(copy_dir, rules)
    held = []
    for stem, langs in product_text.nested_all(copy_dir).items():
        for lang in ("en", "ja"):
            for key, text in langs[lang].items():
                if rules.copy_class(stem, key) == "held":
                    held.append({"key": f"{stem}.{key}", "lang": lang, "text": text})
    if len(held) != loader_held:
        sys.exit(f"stop: {len(held)} held-back rows read here, but the reader counts {loader_held}")
    out = {"published": published, "held": held, "loaderHeld": loader_held}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
