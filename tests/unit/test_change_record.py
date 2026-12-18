"""The model change record check (#1242, decision 0082 points 4 and 6): GitHub event fixtures for each case, read from GITHUB_EVENT_PATH."""

import json

import pytest

from dt.__main__ import main as dt_main
from dt.registry import change_record as C

RUN_ID = "0123456789abcdef0123456789abcdef"
RUN_URL = f"https://mlflow.example/#/experiments/7/runs/{RUN_ID}"


def event(body, labels=("kind/build", "experiment")):
    return {
        "action": "opened",
        "pull_request": {"number": 1300, "body": body, "labels": [{"name": n} for n in labels]},
    }


@pytest.fixture()
def run_on(tmp_path, monkeypatch):
    def run(payload):
        path = tmp_path / "event.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
        return dt_main(["change-record"])

    return run


@pytest.mark.parametrize(
    "body",
    [
        f"Experiment #1300. Scored: {RUN_URL}",
        f"Closes #1300\n\nThe evaluation run is runs:/{RUN_ID}/model.",
    ],
)
def test_a_labelled_pull_request_with_an_issue_and_a_run_passes(run_on, body):
    assert run_on(event(body)) == 0


@pytest.mark.parametrize(
    "body, missing",
    [
        (f"Scored: {RUN_URL}", ["names no issue"]),
        ("Experiment #1300, run to follow.", ["links no MLflow run"]),
        ("", ["names no issue", "links no MLflow run"]),
        (None, ["names no issue", "links no MLflow run"]),
        (
            f"See https://github.com/o/r/pull/12#issuecomment-1 and runs:/{RUN_ID[:8]}",
            ["names no issue", "links no MLflow run"],
        ),
    ],
)
def test_a_labelled_pull_request_lacking_an_issue_or_a_run_fails(run_on, capsys, body, missing):
    assert run_on(event(body)) == 1
    err = capsys.readouterr().err
    for text in missing:
        assert text in err
    assert len(err.strip().splitlines()) == len(missing)


def test_an_unlabelled_pull_request_passes(run_on):
    assert run_on(event("", labels=("kind/build",))) == 0
    assert run_on(event("", labels=())) == 0


def test_an_event_without_a_pull_request_passes(run_on):
    assert run_on({"action": "push", "ref": "refs/heads/main"}) == 0


def test_no_event_passes(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    assert C.main([]) == 0
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "absent.json"))
    assert C.main([]) == 0
