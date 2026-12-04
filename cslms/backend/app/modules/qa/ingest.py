"""Parsers for automated test results (QA-04). Input is untrusted: defusedxml blocks XXE,
entity expansion and external DTDs; sizes are bounded by the caller."""

from __future__ import annotations

import json
from dataclasses import dataclass

from defusedxml import ElementTree as SafeET


@dataclass
class ParsedResult:
    ref: str          # automation_ref: JUnit "classname.name" or Cucumber scenario id
    title: str
    outcome: str      # passed | failed | skipped
    duration_ms: int | None
    log: str


class IngestError(ValueError):
    pass


def parse_junit(data: bytes) -> list[ParsedResult]:
    try:
        root = SafeET.fromstring(data)
    except Exception as e:  # noqa: BLE001 — any parse/defusedxml error is a client error
        raise IngestError(f"Invalid JUnit XML: {type(e).__name__}") from None
    out: list[ParsedResult] = []
    for tc in root.iter("testcase"):
        name = (tc.get("name") or "").strip()
        if not name:
            continue
        cls = (tc.get("classname") or "").strip()
        failure = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
        if failure is not None:
            outcome = "failed"
            log = ((failure.get("message") or "") + "\n" + (failure.text or "")).strip()
        elif tc.find("skipped") is not None:
            outcome, log = "skipped", (tc.find("skipped").get("message") or "")
        else:
            outcome, log = "passed", ""
        try:
            dur = int(float(tc.get("time") or 0) * 1000)
        except ValueError:
            dur = None
        out.append(ParsedResult(ref=f"{cls}.{name}" if cls else name, title=name[:255], outcome=outcome,
                                duration_ms=dur, log=log[:4000]))
    return out


def parse_cucumber(data: bytes) -> list[ParsedResult]:
    try:
        features = json.loads(data)
        assert isinstance(features, list)
    except Exception:  # noqa: BLE001
        raise IngestError("Invalid Cucumber JSON (expected an array of features)") from None
    out: list[ParsedResult] = []
    for f in features:
        for el in (f.get("elements") or []) if isinstance(f, dict) else []:
            if el.get("type", "scenario") != "scenario" or not el.get("id"):
                continue
            statuses, errors, dur = [], [], 0
            for st in el.get("steps") or []:
                r = st.get("result") or {}
                statuses.append(r.get("status", "undefined"))
                if r.get("error_message"):
                    errors.append(str(r["error_message"]))
                dur += int(r.get("duration") or 0)
            if any(s == "failed" for s in statuses):
                outcome = "failed"
            elif statuses and all(s == "passed" for s in statuses):
                outcome = "passed"
            else:
                outcome = "skipped"
            out.append(ParsedResult(ref=str(el["id"])[:500], title=str(el.get("name") or el["id"])[:255],
                                    outcome=outcome, duration_ms=dur // 1_000_000 if dur else None,
                                    log="\n".join(errors)[:4000]))
    return out
