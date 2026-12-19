# Docker Workspaces

Install `.[docker]`, start a Linux Docker Engine (including Docker Desktop in
Linux container mode), and preload a trusted `python:3.12-alpine` image or
configure a preloaded equivalent with `/bin/sleep`, `/bin/sh`, and
`/usr/local/bin/python3`. The adapter never pulls an image implicitly.

```python
from agentic.sandbox import DockerSandbox, WorkspaceToolProvider

async with DockerSandbox() as sandbox:
    await sandbox.write_text("notes/task.txt", "Example input")
    result = await sandbox.execute("wc -c < notes/task.txt")
    if result.returncode:
        raise RuntimeError(result.output)
    tools = WorkspaceToolProvider(sandbox)  # Pass in Agent(..., tool_sets=[tools]).
```

- Each session has an independent ephemeral workspace. Containers run without
  networking, host mounts, added capabilities, or root privileges, with a
  read-only root filesystem and bounded CPU, memory, process count and workspace.
  File APIs accept relative POSIX paths, do not follow symlinks, and handle
  regular UTF-8 files up to 64 KiB. Workspace contents are lost on exit. When
  entering the context under `tenant_scope`, keep that scope active through
  cleanup; other tenants cannot use or close the same session object.
- Timeout, cancellation during execution, or command output overflow removes
  the entire container rather than attempting to reuse an uncertain session.
  The tool provider exposes file reads and optional approval-gated writes, not
  a shell tool. `LocalSandbox` remains a trusted host workspace, not isolation.
- Use trusted images and a private daemon. Docker daemon access is privileged;
  container isolation is not a fleet or multi-tenant hosting policy. If the
  daemon becomes unreachable, reconcile containers labeled
  `org.agentic-framework.sandbox=ephemeral` before retrying.
- Set `AGENTIC_TEST_DOCKER_IMAGE` to the local image name and run
  `python -m pytest integration_tests/test_live_docker_sandbox.py` for real Engine tests. The
  other declared sandbox extras are not enabled by this adapter.

## Run Locally

```sh
uv run --locked --no-dev --group test --extra docker pytest integration_tests/test_live_docker_sandbox.py
```
