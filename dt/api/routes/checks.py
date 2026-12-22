"""The check-result table: the latest answer of each check, or its last few, read from `metadata.check_result` (decision 0049; the rules a row keeps are in dt/publish/check_result.py),
and beside them what is expected: each check a producer writes, with its expected interval derived from the scheduling declarations (check_result.expected())."""

import re
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from dt.api import disclose
from dt.api.app import GRAIN_KEY, MEMBER_REFUSED, READS_KEY
from dt.publish import check_result

CHECK_DEFAULT_LIMIT = 200
CHECK_MAX_LIMIT = 1000
# How many results of each check one answer may carry: the monitoring page's 14-run strips (#352), with room for a month of daily runs.
CHECK_MAX_HISTORY = 30


def expected_for(
    catalogue: list[dict[str, Any]], subject: str | None, check_id: str | None, view: str
) -> list[dict[str, Any]]:
    """The expected checks narrowed as the rows are. A member sees the checks whose rows are member rows, and never the task that schedules one or the audience."""
    internal = view == disclose.INTERNAL
    out = []
    for e in catalogue:
        if (
            (subject is not None and e["subject"] != subject)
            or (check_id is not None and e["check_id"] != check_id)
            or not (internal or e["audience"] == "member")
        ):
            continue
        entry = {
            "checkId": e["check_id"],
            "subject": e["subject"],
            "source": e["source"],
            "expectedEvery": e["expected_every"],
        }
        if internal:
            entry.update({"scheduledBy": e["scheduled_by"], "audience": e["audience"]})
        out.append(entry)
    return out


def add_routes(router: APIRouter, store: Any) -> None:
    catalogue = check_result.expected()  # read once at start; a declared file that cannot be read stops the start rather than serve a guessed interval

    @router.get(
        "/v1/checks",
        response_model=None,
        openapi_extra={GRAIN_KEY: "area_hourly", READS_KEY: ["metadata.check_result"]},
    )  # what a check said and when, no station data: the coarsest grain; the audience is required
    def checks(
        request: Request,
        subject: str | None = None,
        check_id: str | None = None,
        limit: str | None = None,
        history: str | None = None,
    ) -> Any:
        """The last `history` results (default 1: the latest) of each check on each subject and scope, ordered by subject, check id and scope, newest first within each;
        `limit` counts checks, not rows. `expected` lists the checks a producer writes, with the interval its schedule declares. A member sees member rows and only the
        member fields."""
        try:
            count = CHECK_DEFAULT_LIMIT if limit is None else int(limit)
            depth = 1 if history is None else int(history)
        except ValueError:
            count = depth = 0
        if (
            (subject is not None and not check_result.SUBJECT.match(subject))
            or (check_id is not None and not check_result.CHECK_ID.match(check_id))
            or not re.fullmatch(r"[0-9]{1,4}", limit if limit is not None else "1")
            or not 1 <= count <= CHECK_MAX_LIMIT
            or not re.fullmatch(r"[0-9]{1,2}", history if history is not None else "1")
            or not 1 <= depth <= CHECK_MAX_HISTORY
        ):
            return JSONResponse(status_code=400, content=MEMBER_REFUSED)
        view = request.scope["audience_view"]
        return {
            "results": store.check_results(subject, check_id, count, view, history=depth),
            "expected": expected_for(catalogue, subject, check_id, view),
        }
