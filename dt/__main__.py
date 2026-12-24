"""Single entry point: `python -m dt <verb>`.

Three ways to run things had grown up side by side — Makefile targets, loose
scripts, and direct module paths — so the answer to "how do I run this?" depended
on who you asked. One verb list, one place. The Makefile is sugar over this, and a
workflow engine can later call the same verbs without any of it being rewritten.
"""

import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    verbs = {
        "derived": "print the recorded derived quantities",
        "promote": "make a registered run its area's champion (utility run_id --reason ...)",
        "score": "the substation load engine on one area, as a tracked MLflow run (--inputs DIR --area A ...)",
        "model-inputs": "export the substation load engine's input folder (export --out DIR)",
        "estimate-run": "one estimate run of a registered model version (plan --model M --alias A --areas ... | record --run R | fail --run R | card --run R)",
        "evaluation-set": "the registered evaluation set (register MEMBERS --version V ... | show NAME@VERSION)",
        "baseline": "the characterization baseline (pin ... | attach RUN ... | compare CANDIDATE BASELINE)",
        "challenger": "the substation load engine at @challenger, scored and gated (--baseline RUN ... | compare ... | shadow --estimate-run R --baseline B)",
        "model-registry": "the MLflow Model Registry (register ... | resolve NAME | resolve [NAME] --provenance | fragment NAME --gate-run RUN --issue N | promote NAME --gate-run RUN --release data-platform-X.Y.Z | rollback NAME --version N)",
        "experiment": "render an experimentation workspace (new --issue N --slug S ...)",
        "change-record": "check a pull request's model change record (the GitHub event)",
    }
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: python -m dt <verb> [options]\n")
        for k, v in verbs.items():
            print(f"  {k:12} {v}")
        return 0
    verb, rest = argv[0], argv[1:]
    if verb == "derived":
        import json

        from dt.registry import derived

        print(json.dumps(derived.load(), ensure_ascii=False, indent=2))
        return 0
    if verb == "score":
        from dt.engine.substation_load_score import main as m

        return m(rest)
    if verb == "model-inputs":
        from dt.registry.model_inputs import main as m

        return m(rest)
    if verb == "estimate-run":
        from dt.registry.estimate_job import main as m

        return m(rest)
    if verb == "evaluation-set":
        from dt.validate.evaluation_set import main as m

        return m(rest)
    if verb == "baseline":
        from dt.validate.characterization import main as m

        return m(rest)
    if verb == "challenger":
        from dt.validate.challenger import main as m

        return m(rest)
    if verb == "model-registry":
        from dt.registry.model_registry import main as m

        return m(rest)
    if verb == "experiment":
        from dt.registry.experiment import main as m

        return m(rest)
    if verb == "change-record":
        from dt.registry.change_record import main as m

        return m(rest)
    if verb == "promote":
        import argparse

        from dt.registry import runs

        ap = argparse.ArgumentParser(prog="dt promote")
        ap.add_argument("utility")
        ap.add_argument("run_id")
        ap.add_argument("--reason", required=True)
        ap.add_argument("--decision", help="ticket or decision record, e.g. IWA-75")
        a = ap.parse_args(rest)
        reg = runs.promote(a.utility, a.run_id, a.reason, a.decision)
        print(f"{a.run_id} (reg {reg}) is now the champion of {a.utility}")
        return 0
    print(f"unknown verb: {verb}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
