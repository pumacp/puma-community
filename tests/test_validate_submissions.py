"""Run with: python -m unittest discover tests   (needs jsonschema)"""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_submissions as v  # noqa: E402
import verify_submissions as w  # noqa: E402

GOOD = "1d88e49b-5b49-46b9-a8a6-df7bdd5bf80b"  # published with its predictions
NEW = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"


class ValidateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        source = ROOT / "submissions"
        self.record = json.loads((source / f"{GOOD}.json").read_text())
        self.record["submission_id"] = NEW
        self.predictions = (source / f"{GOOD}.predictions.jsonl").read_text()

    def errors(self, record=None, predictions=None, raw=None):
        text = raw or json.dumps(record or self.record)
        (self.folder / f"{NEW}.json").write_text(text)
        path = self.folder / f"{NEW}.predictions.jsonl"
        path.unlink(missing_ok=True)
        if predictions is not None:
            path.write_text(predictions)
        self.found, self.note = v.validate(self.folder, NEW)
        return " | ".join(self.found)

    def changed(self, section, **values):
        record = copy.deepcopy(self.record)
        (record[section] if section else record).update(values)
        return record

    def test_every_published_submission_is_valid(self):
        for path in (ROOT / "submissions").glob("*.json"):
            if not path.name.endswith(".verified.json"):
                self.assertEqual(v.validate(path.parent, path.stem)[0], [], path.name)

    def test_metrics_are_recomputed(self):
        self.assertEqual(self.errors(predictions=self.predictions), "")
        self.assertEqual(self.note, "hash and metrics recomputed")

    def test_invented_metrics_are_rejected(self):
        record = self.changed("metrics", f1_macro=1.0, accuracy=1.0)
        self.assertIn("f1_macro is 1.0, but", self.errors(record, self.predictions))

    def test_small_metric_differences_are_rejected(self):
        accuracy = self.record["metrics"]["accuracy"]
        record = self.changed("metrics", accuracy=accuracy + 0.001)
        self.assertIn("accuracy is", self.errors(record, self.predictions))

    def test_repeated_items_are_rejected(self):
        rows = [json.loads(line) for line in self.predictions.splitlines()]
        rows[1] = rows[0]
        record = self.changed("integrity", predictions_summary_hash=v.predictions_hash(rows))
        found = self.errors(record, "\n".join(map(json.dumps, rows)))
        self.assertIn("repeat an instance_id", found)

    def test_edited_predictions_are_rejected(self):
        edited = self.predictions.replace('"Critical"', '"Major"', 1)
        self.assertIn("predictions_summary_hash", self.errors(predictions=edited))

    def test_missing_or_foreign_predictions_are_rejected(self):
        self.assertIn("199 predictions", self.errors(predictions=self.predictions.split("\n", 1)[1]))
        foreign = self.predictions.replace("CRIT-001", "OTHER-1")
        self.assertIn("not of triage_jira", self.errors(predictions=foreign))

    def status_with_labels(self, change, scenario="triage_jira", keep=lambda row, truth: True):
        """Verify the submission after ``change(row, truth, number)`` edits its labels.

        The hash and the metrics of the record are the ones that the edited labels give.
        """
        truth = v.reference_labels("triage_jira")
        rows = [json.loads(line) for line in self.predictions.splitlines()]
        rows = [row for row in rows if keep(row, truth[row["instance_id"]])]
        for number, row in enumerate(rows):
            row["predicted_label"] = change(row, truth[row["instance_id"]], number)
        pairs = [(truth[r["instance_id"]], r["predicted_label"]) for r in rows]
        record = self.changed("integrity", predictions_summary_hash=v.predictions_hash(rows))
        record["run_metadata"].update(scenario=scenario, n_instances=len(rows))
        record["metrics"].update(
            v.classification_metrics([p for p in pairs if p[1] is not None], sorted(set(truth.values())))
        )
        if scenario == "effort_tawos":
            record["metrics"]["mae"] = 1.0
        self.assertEqual(self.errors(record, "\n".join(map(json.dumps, rows))), "")
        return (*w.verify(self.folder / f"{NEW}.json"), record["metrics"]["f1_macro"])

    def test_unreadable_answers_are_valid_but_not_verified(self):
        def few_answers(row, truth, number):
            return row["predicted_label"] if number % 200 < 31 else None

        def only_hits(empty):
            return lambda row, truth, number: truth if row["predicted_label"] == truth else empty

        for change, missing, f1 in (
            (few_answers, 169, None),
            (lambda row, truth, number: truth if number and number % 4 == 0 else None, 151, 1.0),
            (only_hits(None), 107, 1.0),
            (only_hits(""), 107, None),
            (only_hits("Unknown"), 107, None),
        ):
            with self.subTest(missing=missing, f1=f1):
                status, note, declared = self.status_with_labels(change)
                self.assertEqual(status, "not_applicable")
                self.assertIn(f"{missing} of 200 answers unreadable", note)
                if f1:
                    self.assertEqual(declared, f1)

    def test_unreadable_answers_are_reported_without_reference_labels(self):
        status, note, _ = self.status_with_labels(
            lambda row, truth, number: None if number < 5 else truth, scenario="effort_tawos"
        )
        self.assertEqual(status, "not_applicable")
        self.assertIn("metrics not; 5 of 200 answers unreadable", note)

    def test_part_of_the_reference_items_is_valid_but_not_verified(self):
        status, note, f1 = self.status_with_labels(
            lambda row, truth, number: truth, keep=lambda row, truth: row["predicted_label"] == truth
        )
        self.assertEqual((status, f1), ("not_applicable", 1.0))
        self.assertIn("93 of 200 reference items", note)

    def test_external_predictions_are_not_verified(self):
        record = self.changed(None, puma_version="4.0.1", raw_predictions_url="https://example.com/p")
        self.assertEqual(self.errors(record), "")
        for answer, expected in (("verified", "not_applicable"), ("mismatch", "mismatch")):
            with mock.patch.object(w, "ask_space", return_value=(answer, "x")):
                self.assertEqual(w.verify(self.folder / f"{NEW}.json")[0], expected)

    def test_complete_submission_is_verified(self):
        status, note, _ = self.status_with_labels(lambda row, truth, number: row["predicted_label"])
        self.assertEqual((status, note), ("verified", "hash and metrics recomputed"))

    def test_predictions_are_required_from_the_version_that_sends_them(self):
        self.assertEqual(self.errors(self.changed(None, puma_version="4.0.1")), "")
        self.assertIn("review them by hand", self.note)
        self.assertIn("missing", self.errors(self.changed(None, puma_version="4.1.0")))

    def test_personal_data_is_rejected_and_not_printed(self):
        found = self.errors(self.changed(None, notes="ask someone@example.com"))
        self.assertIn("personal data: email", found)
        self.assertNotIn("example.com", found)
        self.assertIn("contact", self.errors(self.changed("submitter", contact="612345678")))

    def test_inconsistent_records_are_rejected(self):
        for section, values, expected in (
            ("integrity", {"verification_status": "community-verified"}, "can verify"),
            ("run_metadata", {"model": "a b @everyone"}, "Ollama tag"),
            ("run_metadata", {"completed_at": "2020-01-01T00:00:00Z"}, "before"),
            ("run_metadata", {"completed_at": "2999-01-01T00:00:00Z"}, "future"),
            ("run_metadata", {"completed_at": "soon"}, "not a date"),
            ("run_metadata", {"latency_ms_p95": 1}, "latency"),
            ("run_metadata", {"scenario": "effort_tawos"}, "needs the metric mae"),
            ("submitter", {"consent_public_release": False}, "consent"),
            (None, {"submission_id": GOOD}, "filename"),
            ("metrics", {"f1_macro": 1.5}, "schema"),
        ):
            with self.subTest(expected=expected, values=values):
                self.assertIn(expected, self.errors(self.changed(section, **values)))

    def test_ambiguous_json_is_rejected(self):
        text = json.dumps(self.record)
        self.assertIn("NaN", self.errors(raw=json.dumps(self.changed("metrics", accuracy=float("nan")))))
        self.assertIn("repeats", self.errors(raw=text[:-1] + ', "notes": null, "notes": "x"}'))
        self.assertIn("invalid JSON", self.errors(raw="{"))
        self.assertTrue(self.errors(raw="[]"))


class ChangesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.git("init", "-q", "-b", "main")
        (self.repo / "submissions").mkdir()
        (self.repo / f"submissions/{GOOD}.json").write_text("{}")
        self.commit()
        self.git("checkout", "-q", "-b", "pr")

    def git(self, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *identity, *args], cwd=self.repo, check=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def run_script(self):
        self.commit()
        return subprocess.run(
            [sys.executable, ROOT / "scripts/validate_submissions.py", "--base", "main"],
            cwd=self.repo, capture_output=True, text=True,
        )

    def add(self, name, text="x"):
        (self.repo / name).write_text(text)

    def test_valid_submission(self):
        record = json.loads((ROOT / f"submissions/{GOOD}.json").read_text())
        self.add(f"submissions/{NEW}.json", json.dumps({**record, "submission_id": NEW}))
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is valid", result.stdout)

    def test_unacceptable_files(self):
        self.add("submissions/x.html")
        self.add(f"submissions/{NEW}.verified.json")
        self.add(f"submissions/{NEW}.predictions.jsonl")
        self.add(f"submissions/{GOOD}.json", "changed")
        self.add("README.md")
        (self.repo / "submissions/link.json").symlink_to("/etc/hostname")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        for text in ("x.html", "verified.json", "without their", "immutable", "README.md", "regular",
                     "may not change other files"):
            self.assertIn(text, result.stdout)

    def test_deletion_and_unrelated_changes(self):
        self.add("README.md")
        self.add("submissions/README.md")
        self.assertEqual(self.run_script().returncode, 0)
        (self.repo / f"submissions/{GOOD}.json").unlink()
        self.assertEqual(self.run_script().returncode, 1)


class VerifyTest(unittest.TestCase):
    def test_only_checkable_submissions_get_a_sidecar(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary, "submissions")
            folder.mkdir()
            for path in (ROOT / "submissions").glob("*.json*"):
                if not path.name.endswith(".verified.json"):
                    (folder / path.name).write_bytes(path.read_bytes())
            command = [sys.executable, ROOT / "scripts/verify_submissions.py", "--all"]
            subprocess.run(command, cwd=temporary, check=True, capture_output=True)
            sidecars = list(folder.glob("*.verified.json"))
            self.assertEqual([p.name for p in sidecars], [f"{GOOD}.verified.json"])
            self.assertTrue(json.loads(sidecars[0].read_text())["verified"])


if __name__ == "__main__":
    unittest.main()
