# Security Policy

## Reporting a Vulnerability

If you believe you have found a security vulnerability in the PUMA
Community submission infrastructure, please **do not** open a public
GitHub Issue. Instead, report it privately by email to:

**pumacapstoneproject@gmail.com**

Include in your report:

- A description of the vulnerability and its potential impact.
- Steps to reproduce, or a minimal proof-of-concept.
- Any suggested mitigation, if applicable.

We will acknowledge receipt within 7 days and aim to provide a
remediation plan within 30 days for confirmed vulnerabilities.

## Scope

In scope:

- The submission JSON Schema (`schema/submission.v1.json`) and the
  validation workflows in `.github/workflows/`.
- The mirror and notification workflows (when activated).
- The badge generation scripts in `scripts/`.

Out of scope (use a regular GitHub Issue instead):

- Disputes about the scientific validity of a specific submission.
  Submissions are accepted in good faith; correctness of the
  underlying experiment is the submitter's responsibility.
- Requests to remove a submission. Open a regular Issue labelled
  `removal`.

## Trust model

PUMA Community operates under a good-faith collaborative model:

- Validation enforces the structure and consistency of submissions. When the
  predictions are included, it recomputes their hash and, for scenarios with
  labels in `reference/`, the metrics.
- None of this proves that a model was really run: the labels are public, so
  a determined actor could forge the predictions too. Submissions without
  predictions can only be reviewed by hand.
- `puma share-results` and the validation workflow look for personal data in
  the free-text fields. This reduces but does not eliminate the risk.
  Submitters remain responsible for reviewing what they publish; a pull
  request is public as soon as it is opened.

Future versions may introduce signed submissions with public-key
identity. For v1 the model is explicitly "good-faith collaboration".

## Merge safety

Nothing is merged automatically: a maintainer merges each submission. The
validator, the schema and the labels are read from the target branch, so a
pull request cannot relax the rules it is checked against. A pull request that
touches `submissions/` may not change any other path. Third-party actions are
not used, and GitHub's own are pinned by commit.

## Disclosure timeline

We follow a coordinated disclosure approach: once a fix is published,
we wait at least 14 days before publishing the full vulnerability
details.
