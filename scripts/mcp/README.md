# MRS_ROBOT MCP engineering extension

This is an additive Python module for the existing FastMCP server. It is not a
standalone replacement for the existing server or Tunnel. It uses Python 3.10+
standard library, and does not require a new tunnel or credentials for OpenAI.

## Local activation (administrator, on the robot workstation)

1. Inspect the existing MCP service entry point, Python environment, transport and
   user unit. Back up the entry point and unit configuration privately.
2. Fetch the reviewed branch/commit without switching or merging the live checkout:
   `git fetch origin refs/heads/feature/mcp-engineering`.
   Inspect `git show FETCH_HEAD:scripts/mcp/engineering_tools.py`.
   Copy that reviewed module into the existing MCP service's source directory;
   use the actual verified commit instead of a mutable ref for deployment.
3. In the existing server, after constructing its FastMCP instance and before
   starting transport, add:
   ```python
   from engineering_tools import register
   register(mcp)
   ```
   Adapt the import and instance name to the actual server. Preserve all five
   current tools and the existing tunnel configuration.
4. Set the following environment variables in the local service configuration
   (do not commit values for this machine):
   - MRS_MCP_REPO_ROOT: absolute path to the main MRS_ROBOT checkout
   - MRS_MCP_WORKTREE_ROOT: optional separate directory for development worktrees
   - MRS_MCP_ENABLE_BUILD_LOGS: defaults disabled; use only on the private administrator endpoint
   - MRS_MCP_STATE_DIR: optional private state directory
   - MRS_MCP_CLOUDCLI_URL: actual local HTTP loopback endpoint
   - MRS_MCP_CLOUDCLI_JWT_FILE: existing locally provisioned private JWT file
     owned by the service user, permissions 0600 or stricter
   - MRS_MCP_ENABLE_WRITES: defaults to disabled; use 1 only on a private,
     administrator-authorized MCP instance
   - MRS_MCP_ENABLE_AGENT_MESSAGES: defaults to disabled; enable only for private
     authorized use
5. Run py_compile on the actual copied module, check tool registration without
   starting another tunnel, then restart only the MCP service (not ROS, VR,
   navigation, voice, CloudCLI or robot bringup). Keep the existing tunnel
   process and credentials unless the actual transport requires a reconnect.
   Refresh the tool list in ChatGPT if needed.

## New tools

- create_dev_worktree: existing remote feature/fix/future/dev branch, exact SHA,
  preview and matching digest before execution.
- sync_dev_worktree: exact local/remote SHAs, clean worktree, fast-forward only;
  rejects divergent or locally ahead branches. Never updates the live checkout.
- build_dev_worktree: fixed ROS Humble colcon command, allowlisted package,
  isolated worktree and user systemd unit; no ROS launch or hardware actions.
- get_dev_build_status: read registered build unit status.
- get_dev_git_status: branch, HEAD, dirty paths and cached upstream drift.
- get_dev_build_log: optional bounded journal output for a registered build.
- check_dev_python: parse tracked Python files, without importing or executing.
- list_project_agents: list CloudCLI sessions scoped to the main repository and
  its registered development worktrees.
- get_project_agent_messages: optional private access to scoped session messages.

## VR developer onboarding

Use the existing VR/data-collection branch `future/vr/model_alignment`.
Do not create a duplicate developer branch. Its verified starting HEAD was
`8dc59ff314a6de51548a0cc5bed3e2e7aae26e2c`.
Use the default development root and name `VR`. Until MCP writes are deployed,
the operator can create the worktree directly from the existing checkout:

```bash
git fetch origin
mkdir -p ../MRS_ROBOT_worktrees
git worktree add ../MRS_ROBOT_worktrees/VR future/vr/model_alignment
# If the local branch does not exist yet, use instead:
# git worktree add --track -b future/vr/model_alignment ../MRS_ROBOT_worktrees/VR origin/future/vr/model_alignment
git worktree list
```

Run from the main checkout, without switching its branch. If a local branch
or directory already exists, inspect it instead of forcing the command.
Do not copy uncommitted changes or generated install directories. Keep ROS
build/install/log separate, provision machine-local configuration privately,
and do not start competing physical robot controllers.

## Acceptance and boundaries

Verify with a disposable remote development branch and clean test worktree:
preview cannot create a directory; writes disabled rejects execution; exact
commit creation succeeds when enabled; dirty and divergent branches are
rejected; existing worktree and live checkout are not modified. Verify static
syntax checks and one allowed package build, including systemd status and logs.
Validate CloudCLI API compatibility and authentication on the actual host.
Do not start robot nodes or move hardware. Build scripts execute code from the
selected branch: only administrators should build trusted reviewed commits.
External editors and Git commands do not honor the MCP lock; coordinate edits
and builds. A preview digest checks the plan, not caller identity or authorization.

The shared team endpoint must remain read-only unless server-side individual
identity and authorization are implemented. Do not expose unrestricted agent
dispatch, Shell execution, or robot controls. Agent send/stop, deployment and
service restart tools are deliberately not registered here. The local CloudCLI
version and its actual dispatch protocol must be validated first. No automatic
main sync, merge, push, destructive cleanup, or running-service deployment is
included. The host acceptance is pending.
