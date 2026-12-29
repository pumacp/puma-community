"""Run with: python -m unittest discover tests"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import notify  # noqa: E402

WITH_PREDICTIONS = "1d88e49b-5b49-46b9-a8a6-df7bdd5bf80b"
WITHOUT_PREDICTIONS = "3feb663e-1339-4440-9815-147d445bb8b1"
SECRETS = {"DISCORD_WEBHOOK_URL": "x", "TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "x"}


class NotifyTest(unittest.TestCase):
    def sent(self, channel, submission_id):
        """Return the message that would be sent, without sending it."""
        path = ROOT / "submissions" / f"{submission_id}.json"
        argv = ["notify.py", "--channel", channel, "--submission-file", str(path)]
        with (
            mock.patch.object(notify, "_http_post") as post,
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, SECRETS),
        ):
            self.assertEqual(notify.main(), 0)
        return json.dumps(post.call_args.args[1])

    def test_results_without_predictions_are_announced_as_declared(self):
        for channel in ("discord", "telegram"):
            self.assertIn("declared by the submitter", self.sent(channel, WITHOUT_PREDICTIONS))

    def test_results_with_predictions_are_not_announced_as_verified(self):
        for channel in ("discord", "telegram"):
            message = self.sent(channel, WITH_PREDICTIONS)
            self.assertIn("predictions included", message)
            self.assertNotIn("declared", message)
            self.assertNotIn("verified", message)


if __name__ == "__main__":
    unittest.main()
