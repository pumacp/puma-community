#!/usr/bin/env python3
"""Validate the submissions that a pull request adds.

Run from the repository root with the pull request checked out::

    python scripts/validate_submissions.py --base origin/main

A pull request that touches ``submissions/`` may only add ``<uuid>.json`` records and
their optional ``<uuid>.predictions.jsonl``. Each record must satisfy the JSON Schema,
be consistent with itself and contain no personal data. When the predictions are
included, the hash is recomputed, and so are the metrics if ``reference/`` holds the
labels of that scenario.

The checks cannot prove that a model was really run: the labels are public, so
predictions can be forged too. They catch edited metrics, corrupt files and mistakes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
RECORD = re.compile(rf"submissions/({UUID})\.json")
PREDICTIONS = re.compile(rf"submissions/({UUID})\.predictions\.jsonl")
MAX_BYTES = {"record": 64 * 1024, "predictions": 20 * 1024 * 1024}
COLUMNS = ("instance_id", "predicted_label", "predicted_value", "prompt_hash")
MODEL = re.compile(r"[A-Za-z0-9][\w.-]*(?:/[\w.-]+)*(?::[\w.-]+)?", re.ASCII)
PRIMARY_METRIC = {"effort_tawos": "mae", "prioritization_jira": "accuracy"}  # others: f1_macro
# `puma share-results` sends the predictions from this version on.
PREDICTIONS_REQUIRED_FROM = (4, 1, 0)
TOLERANCE = 1e-6
# The only note with which a submission is marked as verified.
RECOMPUTED = "hash and metrics recomputed"

# Same patterns as `puma share-results` (src/puma/community/schema.py in pumacp/puma).
PERSONAL_DATA = {
    "email": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    "ipv4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    "ipv6": r"\b(?:[A-Fa-f0-9]{1,4}:){2,7}[A-Fa-f0-9]{1,4}\b",
    "linux_path": r"/(?:home|Users|root|var|opt|tmp)/[^\s]+",
    "windows_path": r"[A-Z]:\\[^\s]+",
    "spanish_dni": r"\b\d{8}[A-HJ-NP-TV-Z]\b",
    "spanish_nie": r"\b[XYZ]\d{7}[A-HJ-NP-TV-Z]\b",
    "phone_es": r"(?:\+34|0034|34)?[6-9]\d{8}",
    "credit_card": r"\b\d{4}[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b",
    "aws_access_key": r"AKIA[0-9A-Z]{16}",
    "github_token": r"\bgh[pousr]_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{82}\b",
}


class Rejected(Exception):
    """A problem the submitter has to fix."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Rejected("a JSON object repeats a key")
    return result


def _no_constant(name: str) -> None:
    raise Rejected(f"{name} is not valid JSON")


def load_json(text: str) -> Any:
    """Parse strict JSON: no repeated keys, NaN or Infinity."""
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise Rejected(f"invalid JSON ({type(exc).__name__})") from exc


def read(path: Path, kind: str) -> str:
    if path.stat().st_size > MAX_BYTES[kind]:
        raise Rejected(f"larger than {MAX_BYTES[kind]} bytes")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise Rejected("not UTF-8 text") from exc


def changes(base: str) -> list[tuple[str, str, str]]:
    """Return (status, file mode, path) for every change of the pull request."""
    out = subprocess.run(
        ["git", "diff", "--raw", "--no-renames", "-z", f"{base}...HEAD"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", "surrogateescape")
    fields = out.split("\0")[:-1]
    return [
        (meta.split()[4][0], meta.split()[1], path)
        for meta, path in zip(fields[::2], fields[1::2], strict=True)
    ]


def check_changes(changed: list[tuple[str, str, str]]) -> list[str]:
    """Return what makes the set of changed files unacceptable."""
    errors = []
    records = {m[1] for _, _, p in changed if (m := RECORD.fullmatch(p))}
    for status, mode, path in changed:
        match = PREDICTIONS.fullmatch(path)
        if not path.startswith("submissions/"):
            errors.append(f"{path!r}: a submission may not change other files")
        elif status != "A":
            errors.append(f"{path!r}: existing files are immutable; add a new submission")
        elif mode != "100644":
            errors.append(f"{path!r}: must be a regular, non-executable file")
        elif match and match[1] not in records:
            errors.append(f"{path!r}: predictions without their submission record")
        elif not match and not RECORD.fullmatch(path):
            errors.append(f"{path!r}: only <uuid>.json and <uuid>.predictions.jsonl are accepted")
    return errors


def _moment(value: Any, name: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise Rejected(f"{name} is not a date and time") from exc
    if moment.tzinfo is None:
        raise Rejected(f"{name} has no time zone")
    return moment


def check_record(record: dict[str, Any], uuid: str) -> list[str]:
    """Return the inconsistencies of a record that already satisfies the schema."""
    errors = []
    run, metrics = record["run_metadata"], record["metrics"]
    if record.get("submission_id") != uuid:
        errors.append("the filename does not match submission_id")
    if not MODEL.fullmatch(run["model"]):
        errors.append("model is not an Ollama tag")
    primary = PRIMARY_METRIC.get(run["scenario"], "f1_macro")
    if metrics.get(primary) is None:
        errors.append(f"{run['scenario']} needs the metric {primary}")
    if run["latency_ms_p95"] < run["latency_ms_p50"]:
        errors.append("latency_ms_p95 is lower than latency_ms_p50")
    started = _moment(run["started_at"], "started_at")
    completed = _moment(run["completed_at"], "completed_at")
    if completed < started:
        errors.append("completed_at is before started_at")
    if completed > datetime.now(timezone.utc) + timedelta(days=1):
        errors.append("completed_at is in the future")
    submitter = record["submitter"]
    if not all(v is True for k, v in submitter.items() if k.startswith("consent_")):
        errors.append("the three consent fields must be true")
    if record["integrity"].get("verification_status") == "community-verified":
        errors.append("verification_status: only the verification workflow can verify")
    for name, text in (
        ("notes", record.get("notes")),
        ("affiliation", submitter.get("affiliation")),
        ("contact", submitter.get("contact")),
    ):
        # The matched text is never printed: the log is public.
        found = [k for k, p in PERSONAL_DATA.items() if text and re.search(p, text)]
        if found:
            errors.append(f"{name} seems to contain personal data: {', '.join(found)}")
    return errors


def parse_predictions(text: str) -> list[dict[str, Any]]:
    rows = [load_json(line) for line in io.StringIO(text) if line.strip()]
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != set(COLUMNS):
            raise Rejected(f"prediction {number}: the fields must be {', '.join(COLUMNS)}")
        if not isinstance(row["instance_id"], str) or not isinstance(row["prompt_hash"], str):
            raise Rejected(f"prediction {number}: instance_id and prompt_hash must be text")
        if not isinstance(row["predicted_label"], str | None):
            raise Rejected(f"prediction {number}: predicted_label must be text or null")
        if not isinstance(row["predicted_value"], int | float | None):
            raise Rejected(f"prediction {number}: predicted_value must be a number or null")
    return rows


def predictions_hash(rows: list[dict[str, Any]]) -> str:
    """SHA-256 of the canonical CSV, as computed by the PUMA client."""

    def cell(value: Any) -> str:
        if value is None:
            return ""
        return format(value, ".6f") if isinstance(value, float) else str(value)

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    for row in sorted(rows, key=lambda r: r["instance_id"]):
        writer.writerow([cell(row[c]) for c in COLUMNS])
    return hashlib.sha256(buffer.getvalue().rstrip("\n").encode()).hexdigest()


def reference_labels(scenario: str) -> dict[str, str] | None:
    path = ROOT / "reference" / f"{scenario}.csv"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        return {row["instance_id"]: row["label"] for row in csv.DictReader(handle)}


def classification_metrics(pairs: list[tuple[str, str]], labels: list[str]) -> dict[str, float]:
    """Macro F1 and accuracy over (true, predicted) pairs, as PUMA computes them."""
    scores = []
    for label in labels:
        hits = sum(t == p == label for t, p in pairs)
        total = sum(t == label for t, _ in pairs) + sum(p == label for _, p in pairs)
        scores.append(2 * hits / total if total else 0.0)
    return {
        "f1_macro": sum(scores) / len(scores),
        "accuracy": sum(t == p for t, p in pairs) / len(pairs),
    }


def check_predictions(record: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[list[str], str]:
    """Compare the predictions with the record; also say what was recomputed."""
    if not rows:
        return ["the predictions file is empty"], ""
    errors = []
    run, metrics = record["run_metadata"], record["metrics"]
    ids = [row["instance_id"] for row in rows]
    if len(set(ids)) != len(ids):
        errors.append("the predictions repeat an instance_id")
    if len(rows) != run["n_instances"]:
        errors.append(f"{len(rows)} predictions, but n_instances is {run['n_instances']}")
    if predictions_hash(rows) != record["integrity"]["predictions_summary_hash"]:
        errors.append("predictions_summary_hash does not match the predictions")
    labels = reference_labels(run["scenario"])
    classes = set(labels.values()) if labels else None
    # Metrics over part of the answers cannot be compared with those of a complete run.
    unreadable = sum(
        not r["predicted_label"] or (classes is not None and r["predicted_label"] not in classes)
        for r in rows
    )
    missing = f"; {unreadable} of {len(rows)} answers unreadable" if unreadable else ""
    if labels is None:
        return errors, "hash recomputed, metrics not" + missing
    if unknown := sum(i not in labels for i in ids):
        return [*errors, f"{unknown} predictions are not of {run['scenario']} instances"], ""
    # A file without the hard questions gives better metrics than a complete one.
    if len(set(ids)) < len(labels):
        missing = f"; {len(set(ids))} of {len(labels)} reference items" + missing
    # PUMA leaves unreadable answers out of the metrics.
    pairs = [(labels[r["instance_id"]], p) for r in rows if (p := r["predicted_label"]) is not None]
    if not pairs:
        return [*errors, "no prediction has a label"], ""
    for name, value in classification_metrics(pairs, sorted(set(labels.values()))).items():
        declared = metrics.get(name)
        if declared is not None and abs(declared - value) > TOLERANCE:
            errors.append(f"{name} is {declared}, but the predictions give {value:.6f}")
    return errors, RECOMPUTED + missing


def validate(folder: Path, uuid: str) -> tuple[list[str], str]:
    """Return the errors of one submission and a note about its evidence."""
    try:
        record = load_json(read(folder / f"{uuid}.json", "record"))
        schema = json.loads((ROOT / "schema/submission.v1.json").read_text(encoding="utf-8"))
        errors = [
            f"schema: {'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message[:200]}"
            for e in Draft202012Validator(schema).iter_errors(record)
        ]
        if errors:
            return errors, ""
        errors = check_record(record, uuid)
        path = folder / f"{uuid}.predictions.jsonl"
        if not path.exists():
            version = tuple(int(n) for n in record["puma_version"].split("-")[0].split("."))
            if version >= PREDICTIONS_REQUIRED_FROM:
                errors.append(f"{uuid}.predictions.jsonl is missing")
            return errors, "no predictions: the metrics cannot be checked, review them by hand"
        found, note = check_predictions(record, parse_predictions(read(path, "predictions")))
        return errors + found, note
    except Rejected as exc:
        return [str(exc)], ""


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="branch the pull request targets")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="checked-out pull request")
    args = parser.parse_args()

    changed = changes(args.base)
    touched = {path for _, _, path in changed if path.startswith("submissions/")}
    if not touched - {"submissions/README.md"}:
        print("No submission to validate.")
        return 0
    errors = check_changes(changed)
    if not errors:
        for _, _, path in changed:
            if match := RECORD.fullmatch(path):
                found, note = validate(args.repo / "submissions", match[1])
                errors += [f"{match[1]}: {error}" for error in found]
                if not found:
                    print(f"- `{match[1]}` is valid ({note}).")
    for error in errors:
        print(f"- ERROR {error}".replace("\n", " "))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
