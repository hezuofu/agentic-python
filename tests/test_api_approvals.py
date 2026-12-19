import asyncio
import json

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ContextBudget,
    ModelResponse,
    RuntimeComponents,
    ToolCall,
    function_tool,
)
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.tenancy import TenantPrincipal, tenant_scope
from agentic.tracing.cost import TokenRates

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("approve", [False, True])
async def test_http_approval_survives_new_app_and_checks_access(tmp_path, streamed, approve):
    from api.limits import ChatLimits
    from api.main import create_app

    calls = []

    @function_tool(needs_approval=True)
    def write(value: str) -> str:
        calls.append(value)
        return value

    class Model:
        model = "default"

        async def generate(self, messages, tools, *, system):
            if messages[-1].role == "tool":
                return ModelResponse(text=self.model)
            return ModelResponse(tool_calls=[ToolCall("write", {"value": "private"}, "call")])

    grants = {"chat": frozenset({"write"})}
    principals = {
        "caller": TenantPrincipal("team", "caller", grants),
        "reviewer": TenantPrincipal("team", "reviewer", grants, True),
        "other": TenantPrincipal("other", "reviewer", grants, True),
        "no-tool": TenantPrincipal("team", "reviewer", {"chat": frozenset()}, True),
    }

    def headers(token):
        return {"Authorization": f"Bearer {token}"}

    def client():
        app = create_app(
            lambda: AgentRuntime(Agent("chat", model=Model(), tools=[write])),
            authenticate=principals.get,
            checkpoint_store=SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test"),
            limits=ChatLimits(max_body_bytes=256),
            available_models=("selected",),
        )
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async with client() as first:
        response = await first.post(
            "/v1/chat/stream" if streamed else "/v1/chat",
            json={"input": "start", "model": "selected"},
            headers=headers("caller"),
        )
        if streamed:
            event, data = response.text.strip().splitlines()
            assert event == "event: approval_required"
            paused = json.loads(data.removeprefix("data: "))
        else:
            assert response.status_code == 409
            paused = response.json()
        assert paused["code"] == "approval_required" and "private" not in response.text

    resource = f"/v1/runs/{paused['run_id']}/approval"
    async with client() as second:
        for token, status in [("bad", 401), ("caller", 403), ("no-tool", 403), ("other", 404)]:
            denied = await second.get(resource, headers=headers(token))
            assert denied.status_code == status and "private" not in denied.text
        accepted = headers("reviewer")
        details = await second.get(resource, headers=accepted)
        assert details.status_code == 200 and details.headers["cache-control"] == "no-store"
        assert details.json()["arguments"] == {"value": "private"}
        request_id = details.json()["request_id"]
        mismatch = await second.post(
            resource, headers=accepted, json={"request_id": "stale", "approved": approve}
        )
        assert mismatch.json()["code"] == "approval_mismatch"
        large = await second.post(resource, headers=accepted, content=b"x" * 257)
        assert large.status_code == 413
        body = {"request_id": request_id, "approved": approve}
        invalid = await second.post(resource, headers=accepted, json={**body, "reviewer": "fake"})
        assert invalid.status_code == 422
        responses = await asyncio.gather(
            *(second.post(resource, headers=accepted, json=body) for _ in range(2))
        )
        if approve:
            assert sorted(r.status_code for r in responses) == [200, 409]
            assert next(r for r in responses if r.status_code == 200).json()["output"] == "selected"
            assert calls == ["private"]
        else:
            assert [r.status_code for r in responses] == [409, 409]
            assert {r.json()["code"] for r in responses} & {"approval_rejected"}
            assert calls == []
        assert (await second.get(resource, headers=accepted)).json()[
            "code"
        ] == "approval_not_pending"


def test_http_approvals_require_authentication(tmp_path):
    from api.main import create_app

    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test")
    with pytest.raises(ValueError, match="require authentication"):
        create_app(checkpoint_store=store)


async def test_http_run_timeout_settles_checkpoint(tmp_path):
    from api.limits import ChatLimits
    from api.main import create_app

    class Model:
        async def generate(self, messages, tools, *, system):
            await asyncio.Future()

    reviewer = TenantPrincipal("team", "reviewer", {"chat": frozenset()}, True)
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test")
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=Model())),
        authenticate=lambda _: reviewer,
        checkpoint_store=store,
        limits=ChatLimits(run_timeout=0.25),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/chat", json={"input": "start"}, headers={"Authorization": "Bearer test"}
        )
    assert response.status_code == 504
    with tenant_scope(reviewer):
        assert (await store.get(response.json()["run_id"])).status == "cancelled"


async def test_activity_stream_resumes_checkpoint_with_redacted_tool_events(tmp_path):
    from api.main import create_app

    @function_tool(needs_approval=True)
    def write(value: str) -> str:
        return value

    class Model:
        async def generate(self, messages, tools, *, system):
            if messages[-1].role == "tool":
                return ModelResponse(text="done")
            return ModelResponse(tool_calls=[ToolCall("write", {"value": "private"}, "call")])

    grants = {"chat": frozenset({"write"})}
    identities = {
        "caller": TenantPrincipal("team", "caller", grants),
        "reviewer": TenantPrincipal("team", "reviewer", grants, True),
        "other": TenantPrincipal("other", "reviewer", grants, True),
    }
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test")
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=Model(), tools=[write])),
        authenticate=identities.get,
        checkpoint_store=store,
    )

    def auth(token):
        return {"Authorization": f"Bearer {token}"}

    def frames(response):
        return [
            (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
            for frame in response.text.strip().split("\n\n")
            if (lines := frame.splitlines())
        ]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        paused = await client.post(
            "/v1/chat/stream?events=activity", json={"input": "start"}, headers=auth("caller")
        )
        events = frames(paused)
        assert [name for name, _ in events] == [
            "run_started",
            "agent_updated",
            "approval_requested",
        ]
        run_id = events[-1][1]["run_id"]
        assert paused.headers["x-run-id"] == events[0][1]["run_id"] == run_id
        path = f"/v1/runs/{run_id}"
        status = await client.get(path, headers=auth("caller"))
        assert status.json() == {
            "run_id": run_id,
            "status": "paused",
            "approval_required": True,
        }
        assert (await client.get(path, headers=auth("other"))).status_code == 404
        assert (await client.get(path + "/approval", headers=auth("caller"))).status_code == 403
        decision = {"request_id": "call", "approved": True}
        resumed = await client.post(
            path + "/approval/stream", json=decision, headers=auth("reviewer")
        )
        assert resumed.status_code == 200
        events = frames(resumed)
        assert [name for name, _ in events] == [
            "agent_updated",
            "tool_called",
            "tool_output",
            "message_output_created",
            "completed",
        ]
        assert all(data["run_id"] == run_id for _, data in events)
        assert events[1][1]["tool_name"] == "write"
        assert events[1][1]["call_id"] == events[2][1]["call_id"] == "call"
        assert "private" not in resumed.text and events[-1][1]["output"] == "done"
        assert (await client.get(path, headers=auth("caller"))).json()["status"] == "completed"
        repeat = await client.post(
            path + "/approval/stream", json=decision, headers=auth("reviewer")
        )
        assert repeat.status_code == 409


async def test_activity_completion_reports_context_and_priced_model_turns():
    from api.main import create_app

    class Model:
        provider_name = "local"
        model = "test"

        async def generate(self, messages, tools, *, system):
            return ModelResponse(
                text="done",
                usage={"input_tokens": 10, "output_tokens": 5, "cached_input_tokens": 2},
            )

    app = create_app(
        lambda: AgentRuntime(
            Agent("chat", model=Model()),
            components=RuntimeComponents(context_budget=ContextBudget(1000, 100)),
        ),
        token_rates={("local", "test"): TokenRates(1, 4, 0.5)},
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await client.post("/v1/chat?events=activity", json={"input": "hello"})
        stream = await client.post("/v1/chat/stream?events=activity", json={"input": "hello"})
    assert result.status_code == stream.status_code == 200
    completed = json.loads(stream.text.strip().splitlines()[-1].removeprefix("data: "))
    for payload in (result.json(), completed):
        assert payload["estimated_cost_usd"] == pytest.approx(0.000029)
        assert payload["context"]["agentic.context.messages"] == 1
        assert payload["context"]["agentic.context.input_limit"] == 900
        assert 0 < payload["context"]["agentic.context.estimated_input_tokens"] <= 900
