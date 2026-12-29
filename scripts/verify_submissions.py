"""Write ``<id>.verified.json`` for the submissions that can be verified.

A submission is verified when its predictions are in ``submissions/`` and both the hash
and the metrics recomputed from them match the record. They must cover every item of
``reference/`` and all have a valid label: metrics over part of the items are not
comparable. A submission that only gives a ``raw_predictions_url`` has its hash checked by
the Verifier Space, which does not see the metrics, so it is not verified. Anything else
is logged and gets no sidecar. Submissions that already have a sidecar are skipped.

By default only the submissions added in the latest push are read; ``--all`` reads every one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from validate_submissions import RECOMPUTED, RECORD, validate

VERIFIER_SPACE = "pumaproject/puma-verifier"


def added_submissions(before: str) -> list[Path]:
    """Return the submission records added since ``before``."""
    out = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=A", before, "HEAD", "--", "submissions/"],
        capture_output=True, text=True, check=True,
    ).stdout
    return [Path(line) for line in out.splitlines() if RECORD.fullmatch(line)]


def ask_space(submission: dict) -> tuple[str, str]:
    """Return (status, message) of the Verifier Space for a raw_predictions_url."""
    from gradio_client import Client

    client = Client(VERIFIER_SPACE, token=os.environ.get("HF_TOKEN"))
    result = client.predict(
        submission["raw_predictions_url"],
        submission["integrity"]["predictions_summary_hash"],
        api_name="/verify",
    )
    return result.get("status", "error"), result.get("message", "")


def verify(path: Path) -> tuple[str, str]:
    submission = json.loads(path.read_text(encoding="utf-8"))
    if path.with_name(f"{path.stem}.predictions.jsonl").exists():
        errors, note = validate(path.parent, path.stem)
        if errors:
            return "mismatch", "; ".join(errors)
        return ("verified" if note == RECOMPUTED else "not_applicable"), note
    if submission.get("raw_predictions_url"):
        status, message = ask_space(submission)
        if status == "verified":
            return "not_applicable", "hash confirmed by the Verifier Space, metrics not checked"
        return status, message
    return "not_applicable", "no predictions to check"


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--all", action="store_true", help="read every submission")
    parser.add_argument("--before", default="HEAD~1", help="commit before the push")
    args = parser.parse_args()
    # GitHub sends zeros when a branch is new: there is no previous commit.
    before = "HEAD~1" if re.fullmatch(r"0*", args.before) else args.before

    if args.all:
        paths = [p for p in sorted(Path("submissions").glob("*.json")) if RECORD.fullmatch(str(p))]
    else:
        try:
            paths = added_submissions(before)
        except subprocess.CalledProcessError as exc:
            print(f"ERROR: cannot list the added submissions: {exc.stderr.strip()}", file=sys.stderr)
            return 1

    failed = 0
    for path in paths:
        sidecar = path.with_name(f"{path.stem}.verified.json")
        if sidecar.exists():
            continue
        try:
            status, message = verify(path)
        except Exception as exc:  # one failure must not stop the others
            print(f"{path.stem}: ERROR {type(exc).__name__}")
            failed = 1
            continue
        print(f"{path.stem}: {status} ({message})")
        if status == "verified":
            digest = json.loads(path.read_text(encoding="utf-8"))["integrity"]["predictions_summary_hash"]
            sidecar.write_text(
                json.dumps(
                    {
                        "submission_id": path.stem,
                        "verified": True,
                        "status": status,
                        "computed_hash": digest,
                        "declared_hash": digest,
                        "message": message,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
    return failed


if __name__ == "__main__":
    sys.exit(main())
