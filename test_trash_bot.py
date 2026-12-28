"""Tests against a fake Slack: no tokens or network needed, and nothing is deleted."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

# Set before importing, and .env never overrides what's already set, so a real
# .env in this folder isn't used.
FAKE_ENV = {
    "SLACK_APP_TOKEN": "xapp-fake", "SLACK_BOT_TOKEN": "xoxb-fake", "SLACK_ADMIN_USER_TOKEN": "xoxp-fake",
    "DELETE_ENABLED": "", "TRASH_EMOJIS": "", "TRASH_ACCESS": "", "TRASH_RANGE_ACCESS": "",
    "CATCH_UP_EVERY_MINUTES": "", "DATA_DIR": tempfile.mkdtemp(),
}
os.environ.update(FAKE_ENV)

import bulk_delete  # noqa: E402
import range_command  # noqa: E402
import trash_bot  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN, MEMBER = "U_ADMIN", "U_MEMBER"


class FakeSlack:
    """Messages are {(channel, ts): {"reactions": {emoji: [users]}, "replies": [ts]}}."""

    def __init__(self, messages, bot_channels=("C1",)):
        self.messages = messages
        self.deleted = []
        self.client = MagicMock()
        self.client.users_info.side_effect = lambda user: {"user": {"is_admin": user == ADMIN}}
        self.client.users_conversations.side_effect = lambda **_: {"channels": [{"id": c} for c in bot_channels]}
        self.client.conversations_replies.side_effect = lambda channel, ts, **_: {
            "messages": [{"ts": ts}] + [{"ts": r, "thread_ts": ts} for r in messages[channel, ts].get("replies", [])]}
        self.client.reactions_get.side_effect = lambda channel, timestamp, **_: {"message": {"reactions": [
            {"name": e, "users": u} for e, u in messages[channel, timestamp]["reactions"].items()]}}
        self.admin = MagicMock()
        self.admin.search_messages.side_effect = self.search
        self.admin.chat_delete.side_effect = lambda channel, ts: self.deleted.append(ts)

    def search(self, query, page, **_):
        """One result per page, to exercise paging."""
        emoji = query[len("has::"):-1]
        hits = [{"channel": {"id": c}, "ts": ts} for (c, ts), m in self.messages.items() if emoji in m["reactions"]]
        return {"messages": {"matches": hits[page - 1:page], "paging": {"pages": max(1, len(hits))}}}


class Base(unittest.TestCase):
    def setup_bot(self, messages, emojis=("wastebasket",), access="admins", enabled=True, **kwargs):
        slack = FakeSlack(messages, **kwargs)
        for name, value in (("admin", slack.admin), ("TRIGGER_EMOJIS", set(emojis)),
                            ("TRASH_ACCESS", access), ("DELETE_ENABLED", enabled)):
            p = patch.object(trash_bot, name, value)
            p.start()
            self.addCleanup(p.stop)
        return slack

    def react(self, slack, user, ts="1", emoji="wastebasket"):
        trash_bot.on_reaction({"reaction": emoji, "user": user,
                               "item": {"type": "message", "channel": "C1", "ts": ts}}, slack.client)


class Reactions(Base):
    MESSAGES = {("C1", "1"): {"reactions": {}, "replies": ["2", "3"]}}

    def test_admin_deletes_thread_replies_first(self):
        slack = self.setup_bot(self.MESSAGES)
        self.react(slack, ADMIN)
        self.assertEqual(slack.deleted, ["3", "2", "1"])

    def test_member_needs_everyone(self):
        slack = self.setup_bot(self.MESSAGES)
        self.react(slack, MEMBER)
        self.assertEqual(slack.deleted, [])
        slack = self.setup_bot(self.MESSAGES, access="everyone")
        self.react(slack, MEMBER)
        self.assertEqual(slack.deleted, ["3", "2", "1"])

    def test_custom_emoji_replaces_the_default(self):
        slack = self.setup_bot(self.MESSAGES, emojis=("yeet",))
        self.react(slack, ADMIN)
        self.assertEqual(slack.deleted, [])
        self.react(slack, ADMIN, emoji="yeet")
        self.assertEqual(slack.deleted, ["3", "2", "1"])

    def test_skin_tone_counts(self):
        slack = self.setup_bot(self.MESSAGES, emojis=("wave",))
        self.react(slack, ADMIN, emoji="wave::skin-tone-3")
        self.assertEqual(slack.deleted, ["3", "2", "1"])

    def test_preview_mode_deletes_nothing(self):
        slack = self.setup_bot(self.MESSAGES, enabled=False)
        self.react(slack, ADMIN)
        self.assertEqual(slack.deleted, [])


class CatchUp(Base):
    MESSAGES = {
        ("C1", "10"): {"reactions": {"wastebasket": [MEMBER]}},
        ("C1", "11"): {"reactions": {"wastebasket": [MEMBER, ADMIN]}},
        ("C1", "12"): {"reactions": {"yeet": [ADMIN]}},
        ("C1", "13"): {"reactions": {"yeet": [ADMIN], "wastebasket": [ADMIN]}},
        ("C1", "14"): {"reactions": {"wastebasket": [MEMBER], "tada": [ADMIN]}},
        ("C2", "15"): {"reactions": {"wastebasket": [ADMIN]}},
    }

    def swept(self, **kwargs):
        slack = self.setup_bot(self.MESSAGES, **kwargs)
        trash_bot.catch_up(slack.client)
        return sorted(slack.deleted)

    def test_admins_only(self):
        self.assertEqual(self.swept(), ["11", "13"])

    def test_everyone(self):
        self.assertEqual(self.swept(access="everyone"), ["10", "11", "13", "14"])

    def test_every_emoji_is_swept_and_nothing_deleted_twice(self):
        self.assertEqual(self.swept(emojis=("wastebasket", "yeet")), ["11", "12", "13"])

    def test_preview_mode_deletes_nothing(self):
        self.assertEqual(self.swept(enabled=False), [])


class BulkDelete(Base):
    MESSAGES = [{"ts": "1700000000.0", "user": "U1", "text": "hi"}]

    def test_range_preview_has_no_delete_button_in_preview_mode(self):
        for enabled, expected in ((False, False), (True, True)):
            with patch.object(range_command, "DELETE_ENABLED", enabled):
                msg = range_command.preview_message("C1", "general", "all messages", self.MESSAGES, False, ADMIN, None, None)
            self.assertEqual(any(b["type"] == "actions" for b in msg["blocks"]), expected)

    def test_command_line_delete_refused_in_preview_mode(self):
        args = MagicMock(channel="general", after=None, before=None, keep_files=True, delete=True)
        with patch.object(bulk_delete, "find_channel", return_value={"id": "C1", "name": "general"}), \
                patch.object(bulk_delete, "collect", return_value=self.MESSAGES), \
                patch.object(bulk_delete, "DELETE_ENABLED", False), \
                patch.object(bulk_delete, "delete_all") as delete_all:
            self.assertEqual(bulk_delete.run(MagicMock(), args, confirm=lambda _: "DELETE"), 1)
        delete_all.assert_not_called()


class Settings(unittest.TestCase):
    def load(self, **env):
        code = "import trash_bot as t; print(sorted(t.TRIGGER_EMOJIS), t.TRASH_ACCESS, t.DELETE_ENABLED)"
        return subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, **FAKE_ENV, "PYTHONUTF8": "1", **env})

    def test_defaults_are_the_safe_ones(self):
        self.assertEqual(self.load().stdout.strip(), "['wastebasket'] admins False")

    def test_emoji_names_are_tidied(self):
        self.assertIn("['+1', 'yeet']", self.load(TRASH_EMOJIS=" :Yeet: , :+1::skin-tone-2:, ").stdout)

    def test_mistakes_are_explained(self):
        for env, hint in (({"TRASH_EMOJIS": "🗑️"}, "not the pictures"),
                          ({"SLACK_BOT_TOKEN": "xoxb-..."}, "SLACK_BOT_TOKEN"),
                          ({"SLACK_BOT_TOKEN": "xoxp-swapped"}, "should start with xoxb-")):
            result = self.load(**env)
            self.assertEqual(result.returncode, 1)
            self.assertIn(hint, result.stderr)


class Readme(unittest.TestCase):
    def test_create_app_link_matches_manifest(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            link = f.read().split("[Create the app in Slack](")[1].split(")")[0]
        with open(os.path.join(HERE, "manifest.yml"), encoding="utf-8") as f:
            self.assertEqual(parse_qs(urlparse(link).query)["manifest_yaml"], [f.read()])


if __name__ == "__main__":
    unittest.main()
