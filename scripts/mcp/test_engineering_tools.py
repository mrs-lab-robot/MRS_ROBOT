"""Offline acceptance tests: python3 -m unittest discover -s scripts/mcp -v."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import engineering_tools as ext


class FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn
        return decorator


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], text=True,
        stderr=subprocess.STDOUT).strip()


class EngineeringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.remote, self.root, self.devs = base / "remote.git", base / "main", base / "devs"
        self.remote.mkdir()
        self.root.mkdir()
        git(self.remote, "init", "--bare", "-b", "main")
        git(self.root, "init", "-b", "main")
        git(self.root, "config", "user.email", "test@example.invalid")
        git(self.root, "config", "user.name", "MCP test")
        (self.root / "example.py").write_text("x = 1\n")
        git(self.root, "add", "example.py")
        git(self.root, "commit", "-m", "initial")
        git(self.root, "remote", "add", "origin", str(self.remote))
        git(self.root, "push", "-u", "origin", "main")
        git(self.root, "push", "origin", "HEAD:refs/heads/dev/vr-collection")
        self.sha = git(self.root, "rev-parse", "HEAD")
        # Simulate uncommitted live robot code; must not be propagated.
        (self.root / "example.py").write_text("x = 999\n")
        env = patch.dict(os.environ, {
            "MRS_MCP_REPO_ROOT": str(self.root),
            "MRS_MCP_WORKTREE_ROOT": str(self.devs),
            "MRS_MCP_STATE_DIR": str(base / "state"),
            "MRS_MCP_ENABLE_WRITES": "0",
            "MRS_MCP_ENABLE_AGENT_MESSAGES": "0",
            "MRS_MCP_ENABLE_BUILD_LOGS": "0",
        })
        env.start()
        self.addCleanup(env.stop)
        mcp = FakeMCP()
        ext.register(mcp)
        self.tools = mcp.tools

    def test_preview_and_create(self):
        create = self.tools["create_dev_worktree"]
        args = ("VR", "dev/vr-collection", self.sha)
        preview = create(*args)
        self.assertEqual(preview["status"], "preview")
        self.assertFalse((self.devs / "VR").exists())
        with self.assertRaises(RuntimeError):
            create(*args, execute=True, preview_sha256=preview["preview_sha256"])
        with patch.dict(os.environ, {"MRS_MCP_ENABLE_WRITES": "1"}):
            with self.assertRaises(RuntimeError):
                create(*args, execute=True, preview_sha256="incorrect")
            result = create(*args, execute=True, preview_sha256=preview["preview_sha256"])
        self.assertEqual(result["head"], self.sha)
        target = self.devs / "VR"
        self.assertEqual((target / "example.py").read_text(), "x = 1\n")
        self.assertEqual((self.root / "example.py").read_text(), "x = 999\n")
        self.assertEqual(git(self.root, "branch", "--show-current"), "main")
        self.assertEqual(git(target, "rev-parse", "--abbrev-ref", "@{upstream}"),
                         "origin/dev/vr-collection")
        status = self.tools["get_dev_git_status"]("VR")
        self.assertEqual(status["dirty_count"], 0)
        self.assertEqual(status["cached_drift"], {"ahead": 0, "behind": 0})
        self.assertTrue(self.tools["check_dev_python"]("VR", self.sha)["ok"])
        (target / "example.py").write_text("x = 2\n")
        with self.assertRaises(RuntimeError):
            self.tools["check_dev_python"]("VR", self.sha)

    def test_scope_and_default_permissions(self):
        with self.assertRaises(ValueError):
            self.tools["get_dev_git_status"]("../main")
        with self.assertRaises(RuntimeError):
            self.tools["get_project_agent_messages"]("00000000-0000-0000-0000-000000000000")
        with self.assertRaises(RuntimeError):
            self.tools["get_dev_build_log"]("VR")
        with self.assertRaises(ValueError):
            self.tools["build_dev_worktree"]("VR", "unapproved-package", self.sha)


if __name__ == "__main__":
    unittest.main()
