import json
import unittest
from unittest.mock import patch

from cloud import connect


class CloudSetupTest(unittest.TestCase):
    def test_secrets_and_telegram_registration(self):
        base = "https://goose-in-chat.example.workers.dev"
        calls = []
        settings = {}

        def api(method, **params):
            calls.append((method, params))
            return {"url": base + "/telegram"} if len(calls) > 1 else {}

        def upload(argv, **kwargs):
            settings.update(json.loads(kwargs["input"]))
            self.assertNotIn("dummy-token", argv)

        def health(_):
            return {"cards": 200, "configured": bool(settings), "deployment": settings.get("DEPLOY_ID")}

        with patch.object(connect, "health", health), patch.object(connect.subprocess, "run", upload):
            with patch("builtins.print"):
                connect.connect(api, base, "dummy-token", "goose_bot")
        self.assertEqual(settings["BOT_TOKEN"], "dummy-token")
        self.assertEqual(
            [name for name, _ in calls], ["getWebhookInfo", "setMyCommands", "setWebhook", "getWebhookInfo"]
        )
        params = calls[2][1]
        self.assertEqual(params["url"], base + "/telegram")
        self.assertEqual(params["secret_token"], settings["WEBHOOK_SECRET"])
        self.assertEqual(params["max_connections"], 1)

    def test_does_not_replace_another_webhook(self):
        with patch.object(connect, "health", return_value={"cards": 200}):
            with self.assertRaises(SystemExit):
                connect.connect(
                    lambda method: {"url": "https://other.invalid"},
                    "https://example.invalid",
                    "dummy",
                    "bot",
                )
