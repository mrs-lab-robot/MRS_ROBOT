"""Opt-in engineering tools for the existing MRS_ROBOT FastMCP service.

Call register(mcp) from the existing server before starting its transport.
No repository paths, credentials, or hardware actions are embedded here.
"""
import ast
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}")
BRANCH = re.compile(r"(?:feature|fix|future|dev)/[a-zA-Z0-9][a-zA-Z0-9_/-]{0,100}")
SHA = re.compile(r"[0-9a-f]{40}")
SESSION = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
PACKAGES = frozenset({"openflex_vr_bridge", "openarmx_teleop_vr",
    "openarmx_head_teleop_vr_pico", "openarmx_lerobot",
    "lerobot_robot_openflex_follower_ros2",
    "lerobot_teleoperator_openflex_leader_ros2", "openflex_gui",
    "swerve_navigation", "openflex_action_bridge"})


def checked(pattern, value, label):
    if not pattern.fullmatch(value):
        raise ValueError("Invalid " + label)
    return value


def run(*argv, cwd=None, timeout=30, allow_failure=False):
    env = {k: v for k, v in os.environ.items() if k in {
        "HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "SSH_AGENT_PID"}}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    p = subprocess.run(argv, cwd=cwd, env=env, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, check=False)
    if p.returncode and not allow_failure:
        # Do not expose raw remote/credential-helper errors.
        raise RuntimeError(f"{argv[0]} failed (exit {p.returncode})")
    return p


def git(path, *args, **kw):
    return run("git", "-C", str(path), *args, **kw).stdout.strip()


def head(path):
    return git(path, "rev-parse", "HEAD")


def clean(path):
    return not git(path, "status", "--porcelain", "--untracked-files=normal")


def fingerprint(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def register(mcp):
    """Register additive tools without replacing the existing read-only tools."""
    def root():
        value = os.environ.get("MRS_MCP_REPO_ROOT")
        if not value:
            raise RuntimeError("MRS_MCP_REPO_ROOT is not configured")
        path = Path(value).expanduser().resolve(strict=True)
        if Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path:
            raise RuntimeError("Configured path is not a Git checkout root")
        return path

    def devroot():
        value = os.environ.get("MRS_MCP_WORKTREE_ROOT")
        return Path(value).expanduser().resolve() if value else root().parent / "MRS_ROBOT_worktrees"

    def entries():
        output = git(root(), "worktree", "list", "--porcelain")
        result = {}
        for block in output.split("\n\n"):
            fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
            if "worktree" in fields:
                result[Path(fields["worktree"]).resolve()] = fields
        return result

    def worktree(name):
        checked(NAME, name, "worktree name")
        path = devroot() / name
        if path.is_symlink() or path.resolve() not in entries() or not path.is_dir():
            raise ValueError("Not a registered development worktree")
        if path.resolve() == root():
            raise ValueError("Live checkout excluded")
        return path.resolve()

    def unit(name):
        return "mrs-mcp-build-" + checked(NAME, name, "worktree name") + ".service"

    def build_state(name):
        p = run("systemctl", "--user", "show", unit(name),
                "--property=LoadState,ActiveState,SubState,ExecMainStatus,MainPID,Result",
                allow_failure=True)
        result = dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)
        if p.returncode and not result:
            raise RuntimeError("Unable to query user systemd")
        return result

    def idle(name):
        state = build_state(name)
        if state.get("ActiveState") in {"activating", "deactivating", "reloading"} or (
            state.get("ActiveState") == "active" and state.get("SubState") != "exited"
        ):
            raise RuntimeError("Build is still running")

    @contextmanager
    def lock():
        path = Path(os.environ.get("MRS_MCP_STATE_DIR",
            str(Path.home() / ".local/state/mrs-robot-mcp"))).expanduser()
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (path / "engineering.lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another MCP engineering operation is in progress")
            yield

    def authorize(plan, execute, preview_sha256):
        digest = fingerprint(plan)
        if not execute:
            return {"status": "preview", "plan": plan, "preview_sha256": digest}
        if os.environ.get("MRS_MCP_ENABLE_WRITES") != "1":
            raise RuntimeError("Administrator has not enabled engineering writes")
        if preview_sha256 != digest:
            raise RuntimeError("Preview changed or missing; preview again")
        return None

    def remote_head(branch):
        checked(BRANCH, branch, "development branch")
        git(root(), "check-ref-format", "--branch", branch)
        ref = "refs/heads/" + branch
        output = git(root(), "ls-remote", "--exit-code", "--heads", "origin", ref)
        rows = [line.split("\t", 1) for line in output.splitlines()]
        matches = [sha for sha, name in rows if name == ref]
        if len(matches) != 1:
            raise RuntimeError("Remote branch not uniquely found")
        return checked(SHA, matches[0], "remote SHA")

    @mcp.tool()
    def create_dev_worktree(name: str, branch: str, expected_commit: str,
                            execute: bool = False, preview_sha256: str = "") -> dict:
        """Preview/create a development worktree from an existing origin branch.
        Does not change the live checkout, push, or copy ignored data.
        """
        checked(NAME, name, "worktree name")
        checked(SHA, expected_commit, "commit")
        with lock():
            sha = remote_head(branch)
            if sha != expected_commit:
                raise RuntimeError("Remote branch has changed")
            path = devroot() / name
            if path.exists() or path.is_symlink() or path.resolve() in entries():
                raise ValueError("Worktree target already exists")
            local_ref = "refs/heads/" + branch
            exists = run("git", "-C", str(root()), "show-ref", "--verify",
                         "--quiet", local_ref, allow_failure=True).returncode == 0
            if exists and git(root(), "rev-parse", local_ref) != sha:
                raise RuntimeError("Existing local branch differs from requested commit")
            if any(e.get("branch") == local_ref for e in entries().values()):
                raise RuntimeError("Branch already checked out")
            plan = dict(operation="create", name=name, branch=branch, commit=sha,
                        path=str(path), existing_branch=exists)
            result = authorize(plan, execute, preview_sha256)
            if result:
                return result
            git(root(), "fetch", "--no-tags", "origin", "refs/heads/" + branch + ":refs/remotes/origin/" + branch)
            if git(root(), "rev-parse", "FETCH_HEAD") != sha:
                raise RuntimeError("Remote changed during fetch")
            path.parent.mkdir(parents=True, exist_ok=True)
            if exists:
                if git(root(), "rev-parse", local_ref) != sha:
                    raise RuntimeError("Local branch changed")
                git(root(), "worktree", "add", str(path), branch, timeout=180)
            else:
                git(root(), "worktree", "add", "--track", "-b", branch, str(path), "origin/" + branch, timeout=180)
            if head(path) != sha:
                raise RuntimeError("Worktree created but HEAD changed; inspect before using")
            if exists:
                upstream = run("git", "-C", str(path), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", allow_failure=True)
                if upstream.returncode != 0:
                    git(path, "branch", "--set-upstream-to=origin/" + branch, branch)
            return {"status": "completed", "path": str(path), "head": head(path)}

    @mcp.tool()
    def sync_dev_worktree(name: str, expected_head: str, expected_remote: str,
                          execute: bool = False, preview_sha256: str = "") -> dict:
        """Fast-forward a clean development worktree to its same-named origin branch.
        Never resets, stashes, pushes, or changes the live checkout.
        """
        checked(SHA, expected_head, "local commit")
        checked(SHA, expected_remote, "remote commit")
        with lock():
            path = worktree(name)
            idle(name)
            if not clean(path) or head(path) != expected_head:
                raise RuntimeError("Worktree dirty or local HEAD changed")
            branch = git(path, "symbolic-ref", "--short", "HEAD")
            sha = remote_head(branch)
            if sha != expected_remote:
                raise RuntimeError("Remote HEAD changed")
            plan = dict(operation="sync", name=name, branch=branch,
                        local=expected_head, remote=sha)
            result = authorize(plan, execute, preview_sha256)
            if result:
                return result
            git(path, "fetch", "--no-tags", "origin", "refs/heads/" + branch + ":refs/remotes/origin/" + branch)
            if git(path, "rev-parse", "FETCH_HEAD") != sha or not clean(path) or head(path) != expected_head:
                raise RuntimeError("State changed; no merge performed")
            if run("git", "-C", str(path), "merge-base", "--is-ancestor", expected_head, sha, allow_failure=True).returncode != 0:
                raise RuntimeError("Local branch is ahead or divergent; no merge performed")
            git(path, "merge", "--ff-only", sha, timeout=120)
            if head(path) != sha:
                raise RuntimeError("Unexpected post-merge HEAD")
            return {"status": "completed", "head": head(path)}

    @mcp.tool()
    def build_dev_worktree(name: str, package: str, expected_commit: str,
                           execute: bool = False, preview_sha256: str = "") -> dict:
        """Build one allowlisted ROS package and its dependencies in a clean dev
        worktree using an independent user systemd job. Does not launch ROS nodes.
        """
        if package not in PACKAGES:
            raise ValueError("Package is not in the build allowlist")
        checked(SHA, expected_commit, "commit")
        with lock():
            path = worktree(name)
            idle(name)
            if not clean(path) or head(path) != expected_commit:
                raise RuntimeError("Worktree dirty or HEAD changed")
            ws = path / "openflex_ws"
            if not (ws / "src").is_dir() or not Path("/opt/ros/humble/setup.bash").is_file():
                raise RuntimeError("ROS Humble workspace unavailable")
            plan = dict(operation="build", name=name, package=package, commit=expected_commit)
            result = authorize(plan, execute, preview_sha256)
            if result:
                return result
            state = build_state(name)
            if state.get("ActiveState") == "active":
                run("systemctl", "--user", "stop", unit(name))
            elif state.get("ActiveState") == "failed":
                run("systemctl", "--user", "reset-failed", unit(name))
            # Fixed command/arguments; no arbitrary shell strings or launch actions.
            run("systemd-run", "--user", "--unit=" + unit(name),
                "--property=Type=exec", "--property=RemainAfterExit=yes",
                "--working-directory=" + str(ws),
                "/usr/bin/env", "-i", "HOME=" + str(Path.home()),
                "PATH=/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8",
                "/bin/bash", "-c",
                'source /opt/ros/humble/setup.bash && exec colcon build --symlink-install --packages-up-to "$1"',
                "mrs-mcp-build", package, timeout=15)
            return {"status": "submitted", "unit": unit(name), "state": build_state(name)}

    @mcp.tool()
    def get_dev_build_status(name: str) -> dict:
        """Read the status of a registered development build; no service changes."""
        worktree(name)
        return build_state(name)

    @mcp.tool()
    def get_dev_git_status(name: str) -> dict:
        """Read local branch, full commit, dirty paths and cached upstream drift.
        Does not fetch, modify files, or expose source contents.
        """
        path = worktree(name)
        branch = git(path, "symbolic-ref", "--short", "HEAD", allow_failure=True)
        upstream = run("git", "-C", str(path), "rev-parse", "--abbrev-ref",
                       "--symbolic-full-name", "@{upstream}", allow_failure=True)
        tracking = upstream.stdout.strip() if upstream.returncode == 0 else None
        counts = None
        if tracking:
            result = run("git", "-C", str(path), "rev-list", "--left-right",
                         "--count", "HEAD...@{upstream}", allow_failure=True)
            if result.returncode == 0:
                ahead, behind = map(int, result.stdout.split())
                counts = {"ahead": ahead, "behind": behind}
        status = git(path, "status", "--porcelain", "--untracked-files=normal").splitlines()
        return {"path": str(path), "branch": branch or None, "head": head(path),
                "upstream": tracking, "cached_drift": counts,
                "dirty_count": len(status), "dirty_files": status[:100],
                "truncated": len(status) > 100}

    @mcp.tool()
    def get_dev_build_log(name: str, lines: int = 80) -> dict:
        """Read a bounded log of the registered development build only.
        Disabled by default because build logs can contain private information.
        """
        if os.environ.get("MRS_MCP_ENABLE_BUILD_LOGS") != "1":
            raise RuntimeError("Administrator has not enabled build log access")
        worktree(name)
        count = max(1, min(lines, 200))
        p = run("journalctl", "--user", "-u", unit(name), "--no-pager",
                "-n", str(count), "-o", "short-iso", timeout=10, allow_failure=True)
        if p.returncode:
            raise RuntimeError("Build journal unavailable")
        return {"unit": unit(name), "log": p.stdout[-16000:]}

    @mcp.tool()
    def check_dev_python(name: str, expected_commit: str) -> dict:
        """Parse tracked Python sources in a clean development worktree without
        importing or executing them, or writing bytecode.
        """
        checked(SHA, expected_commit, "commit")
        with lock():
            path = worktree(name)
            if not clean(path) or head(path) != expected_commit:
                raise RuntimeError("Worktree dirty or HEAD changed")
            raw = run("git", "-C", str(path), "ls-files", "-z", "--", "*.py").stdout
            count, errors = 0, []
            for relative in raw.split("\0"):
                if not relative:
                    continue
                file = path / relative
                if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(path):
                    continue
                count += 1
                try:
                    ast.parse(file.read_bytes(), filename=relative)
                except (SyntaxError, ValueError) as exc:
                    errors.append({"path": relative, "line": getattr(exc, "lineno", None)})
            return {"ok": not errors, "checked": count, "errors": errors[:50],
                    "error_count": len(errors), "commit": head(path)}

    def cloudcli(path, params=None):
        base = os.environ.get("MRS_MCP_CLOUDCLI_URL", "")
        parsed = urlsplit(base)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"} or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise RuntimeError("Configure a loopback CloudCLI URL")
        value = os.environ.get("MRS_MCP_CLOUDCLI_JWT_FILE")
        if not value:
            raise RuntimeError("CloudCLI authentication file not configured")
        token_path = Path(value).expanduser()
        mode = token_path.stat()
        if mode.st_uid != os.getuid() or not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) & 0o077:
            raise RuntimeError("CloudCLI credential must be a private regular file")
        token = token_path.read_text().strip()
        if not token:
            raise RuntimeError("CloudCLI credential is empty")
        url = base.rstrip("/") + path + ("?" + urlencode(params) if params else "")
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(Request(url, headers={"Authorization": "Bearer " + token}), timeout=8) as response:
                payload = json.loads(response.read(2 * 1024 * 1024))
        except Exception as exc:
            raise RuntimeError("CloudCLI request failed: " + type(exc).__name__) from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise RuntimeError("Unexpected CloudCLI response")
        return payload.get("data")

    def agent_details(session_id):
        checked(SESSION, session_id, "session ID")
        details = cloudcli("/api/providers/sessions/" + session_id)
        project = details.get("project") if isinstance(details, dict) else None
        fullpath = project.get("fullPath") if isinstance(project, dict) else None
        allowed = {root(), *[p for p in entries() if p.parent == devroot()]}
        if not fullpath or Path(fullpath).resolve() not in allowed:
            return None
        return details

    @mcp.tool()
    def list_project_agents(limit: int = 15) -> dict:
        """List recent CloudCLI sessions belonging to this repo or its registered
        worktrees. Requires locally configured CloudCLI credential; no dispatch.
        """
        limit = max(1, min(limit, 30))
        data = cloudcli("/api/providers/sessions/recent", {"limit": limit, "offset": 0})
        running = cloudcli("/api/providers/sessions/running")
        active = {row.get("sessionId") for row in running.get("sessions", [])}
        ids = list(dict.fromkeys([row.get("sessionId") for row in data.get("conversations", [])] + list(active)))
        rows, errors = [], 0
        for sid in ids[:30]:
            if not isinstance(sid, str) or not SESSION.fullmatch(sid):
                continue
            try:
                details = agent_details(sid)
            except RuntimeError:
                errors += 1
                continue
            if details:
                rows.append({"id": sid, "name": details.get("summary"),
                    "provider": details.get("provider"), "running": sid in active,
                    "last_activity": details.get("lastActivity")})
        return {"agents": rows[:limit], "partial": bool(errors or len(ids) > 30),
                "read_errors": errors}

    @mcp.tool()
    def get_project_agent_messages(session_id: str, limit: int = 10) -> dict:
        """Read recent messages from one verified in-scope CloudCLI session.
        Off by default because conversation contents can be sensitive.
        """
        if os.environ.get("MRS_MCP_ENABLE_AGENT_MESSAGES") != "1":
            raise RuntimeError("Administrator has not enabled agent-message access")
        if not agent_details(session_id):
            raise ValueError("Session is outside the registered project")
        data = cloudcli("/api/providers/sessions/" + session_id + "/messages",
                        {"limit": max(1, min(limit, 30)), "offset": 0})
        rows = []
        for item in data.get("messages", []):
            content = item.get("content")
            rows.append({"id": item.get("id"), "role": item.get("role"),
                         "kind": item.get("kind"), "timestamp": item.get("timestamp"),
                         "content": content[:4000] if isinstance(content, str) else None})
        return {"messages": rows, "has_more": data.get("hasMore")}
