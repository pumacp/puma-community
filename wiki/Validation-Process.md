# What Happens After You Submit

When you publish a submission, several automated steps run before it lands
on `main`. The whole pipeline finishes in a few minutes for typical
submissions.

## Step 1 — Pull Request creation

Your local PUMA client opens a Pull Request from your fork (or from a
branch on `pumacp/puma-community` if you have write access) targeting
`main`. The PR title is `submission: <model> · <scenario> · <profile>`.
The PR description embeds a human-readable summary of the submission and a
link to the integrity hash.

## Step 2 — Validation

The `validate-submission` workflow checks:

- The files: only a new `<id>.json` and its `<id>.predictions.jsonl`.
- The JSON Schema (`schema/submission.v1.json`, Draft 2020-12).
- The consistency of dates, latencies, consent and the metric of the scenario.
- Personal data in the free-text fields.

## Step 3 — Predictions

If the predictions are included, the same workflow recomputes their SHA-256 and,
for scenarios with labels in `reference/`, F1-macro and accuracy. If they differ
from the declared values, the check fails. PUMA sends the predictions from version
4.1.0 on; earlier submissions are reviewed by hand.

This does not prove that a model was run: the labels are public.

## Step 4 — Merge

A maintainer reviews and merges the submission. After the merge, the
`verify-submission` workflow adds `<id>.verified.json` if the predictions
reproduced the hash and the metrics. The leaderboard then shows it as verified.

## Step 5 — Badge update

The `update-badges` workflow refreshes the four badges that appear at the
top of the repository README:

- **Submissions** — total accepted submission count.
- **Models** — number of distinct model tags represented.
- **Scenarios** — number of distinct scenarios represented (currently 3).
- **Latest submission** — date of the most recent accepted submission.

The badges are committed back to `main` by the workflow and are typically
visible within a minute of the merge.

## Optional mirrors

If the maintainers have configured the optional Hugging Face, Zenodo, or
Kaggle secrets, the submission is mirrored to those archives via additional
workflows. The status of each mirror is tracked in
[Mirror Locations](Mirror-Locations).
