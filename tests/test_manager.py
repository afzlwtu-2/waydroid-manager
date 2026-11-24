import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run(*args, env=None):
    return subprocess.run(args, text=True, capture_output=True, env=env, timeout=10)


class ProfileTests(unittest.TestCase):
    def test_plan_shares_images_and_keeps_writable_paths_and_targets_separate(self):
        result = run(ROOT / "wmctl", "plan")
        self.assertEqual(result.returncode, 0, result.stderr)
        first, second = json.loads(result.stdout)
        self.assertEqual(first["base_images"], second["base_images"])
        for key in ("system_work_dir", "android_data_dir", "writable_overlay_dir", "bridge", "adb_target",
                    "android_display"):
            self.assertNotEqual(first[key], second[key])
        self.assertEqual(first["android_data_dir"],
                         f"/var/lib/waydroid-manager/{os.getuid()}/wma/data")
        self.assertEqual(first["adb_target"], "192.168.231.10:5555")
        self.assertEqual(first["gateway"], "192.168.231.2")

    def test_rejects_duplicate_and_stock_networks_and_personal_name(self):
        config = (ROOT / "profiles.toml").read_text()
        invalid = [
            ("192.168.232.10", "192.168.231.20", "overlaps"),
            ("192.168.232.10", "192.168.240.20", "overlaps"),
            ("192.168.232.10", "192.168.232.3", "between .4 and .254"),
            ('"wmb"', '"wma"', "duplicate"),
            ("profiles.agent-b", "profiles.personal", "reserved"),
            ("height = 1080", "height = true", "must be integers"),
        ]
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "profiles.toml"
            for original, replacement, explanation in invalid:
                with self.subTest(replacement=replacement):
                    path.write_text(config.replace(original, replacement))
                    result = run(ROOT / "wmctl", "--config", path, "plan")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(explanation, result.stderr)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tool = self.root / "agent-session"
        shutil.copy2(ROOT / "agent-session", self.tool)
        self.lock = self.root / ".agent-session-lock"
        self.draft = self.root / "draft.md"
        self.draft.write_text("# Progress\n\n## Goal\nGoal\n\n## Verification\nChecks\n"
                              "\n## Runtime ownership\nNone\n\n## Next step\nResume\n")

    def claim(self, identity, *args):
        return run(self.tool, "claim", "--session-id", identity, "--chat-path",
                   f"https://example.invalid/chats/{identity}", *args)

    def test_claim_and_explicit_takeover_preserve_previous_chat(self):
        self.assertEqual(self.claim("first").returncode, 0)
        self.assertEqual(self.lock.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.claim("first").returncode, 0)
        original = self.lock.read_bytes()
        self.assertEqual(self.claim("second").returncode, 1)
        self.assertEqual(self.claim("second", "--resume", "stale").returncode, 1)
        self.assertEqual(self.lock.read_bytes(), original)
        self.assertEqual(self.claim("second", "--resume", "first").returncode, 0)
        owner = json.loads(self.lock.read_text())
        self.assertEqual(owner["chat_session_id"], "second")
        self.assertEqual(owner["resumed_from"]["chat_path"],
                         "https://example.invalid/chats/first")

    def test_finish_requires_owner_and_complete_progress(self):
        self.assertEqual(self.claim("first").returncode, 0)
        result = run(self.tool, "finish", self.draft, "--session-id", "second")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.lock.exists())
        invalid = self.root / "invalid.md"
        invalid.write_text(self.draft.read_text().replace("Resume", " "))
        result = run(self.tool, "finish", invalid, "--session-id", "first")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.lock.exists())
        self.assertFalse((self.root / "PROGRESS.md").exists())
        result = run(self.tool, "finish", self.draft, "--session-id", "first")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "PROGRESS.md").read_text(), self.draft.read_text())
        self.assertFalse(self.lock.exists())

    def test_competing_claims_have_one_winner(self):
        processes = [
            subprocess.Popen(
                [self.tool, "claim", "--session-id", identity, "--chat-path",
                 f"https://example.invalid/chats/{identity}"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for identity in ("first", "second")
        ]
        for process in processes:
            process.communicate(timeout=10)
        self.assertEqual(sorted(process.returncode for process in processes), [0, 1])


if __name__ == "__main__":
    unittest.main()
