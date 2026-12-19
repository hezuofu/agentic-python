# Tenant Access

Configure authentication explicitly in a server-owned app factory. For example:

```python
import os

from agentic.tenancy import TenantPrincipal
from api.auth import BearerTokens
from api.main import create_app

app = create_app(authenticate=BearerTokens({
    os.environ["CHAT_BEARER_TOKEN"]: TenantPrincipal("acme", "operator", {"chat": ()}),
}))
```

- Provision random tokens (for example, `secrets.token_urlsafe(32)`) separately
  from provider credentials. Pass them in `Authorization: Bearer <token>`.
  Replace `BearerTokens` with a trusted sync or async identity resolver for
  token expiry, rotation, revocation, or external identity integration. The
  resolver must validate credentials and return a server-owned principal or
  `None`; request fields and tenant headers are never credentials.
- Both chat routes return HTTP 401 for missing or invalid credentials, 403
  for a missing entry-agent grant, and 503 if the resolver fails. These checks
  precede SSE response headers. `/health` remains public. Tool denials during
  an established stream are terminal SSE `error` events.
- The `agents` map is an exact allowlist by agent and tool name. An empty
  tool list grants only model access. Root, handoff, and subagent execution all
  require grants; tool grants apply at schema exposure and invocation, in
  addition to ordinary tool authorization and approvals. Use unique names in
  each trusted agent catalog, and the standard Runner in protected deployments.
- A `tenant_runtime_factory(principal)` can choose server-owned resources. In
  Python integrations, bind verified identities with `tenant_scope(principal)`
  across the run and stream lifetime. For history, create a `TenantSession`
  inside that scope, for example `TenantSession(chat_id, lambda key:
  SQLiteSession(key, db_path))`. The factory must honor the supplied storage
  key. Sessions with the same logical ID in different tenants are separate.
- SQLite checkpoints are tenant-scoped by logical run ID. An authenticated
  tenant reviewer (`review_approvals=True`) may inspect and decide that
  tenant's approvals. Runner checks the reviewer's agent and tool grants
  against the restored run before approving execution; keep the database
  private. Tenant sessions and approvals are shared within the tenant, not
  private to an individual subject. The optional HTTP approval API also
  requires the reviewer's pending tool grant. See [Durable Tool Approvals](http.md#durable-tool-approvals).
- For protected Temporal, expose only `TenantTemporalRuns` through your
  authenticated application. Configure its queue and revision server-side and
  a matching dedicated Worker with `resolve_principal(tenant_id, subject)`.
  Call `start`, `pending_approval`, `decide`, and `result` under a verified
  tenant scope. The Worker reloads the initiator's grants at every activity
  and checks the reviewer again at resume. Keep raw Temporal RPC access,
  history, task queues, and worker credentials private to trusted services.
- This is an application boundary, not isolation from Python code or remote
  services. Plugins, executors, tool implementations, databases, MCP and A2A
  clients are trusted deployment code; provision their credentials and storage
  separately where the service requires tenant-specific access.

Set `AGENTIC_LIVE_MODEL=1` and run `python -m pytest tests/test_api.py -k live_model`
with the API and development dependencies installed to verify authenticated JSON
and SSE against the model configured in `.env`. This sends a test prompt to the
real provider; the ordinary suite does not require provider credentials.

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_tenancy.py
```
