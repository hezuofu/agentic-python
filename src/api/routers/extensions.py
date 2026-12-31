"""Extension routes: skill detail/toggle, MCP connector servers and local plugins."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.capabilities import (
    ConnectorCall,
    ConnectorServerInput,
    ConnectorServerUpdate,
    ConnectorServerView,
    PluginToggle,
    PluginView,
    SkillDetailView,
    SkillToggle,
    SkillView,
)
from api.services.capabilities import SkillBrowser
from api.services.connectors import MCPServerService
from api.services.plugins import PluginCatalog, PluginRecord

_SkillName = Annotated[str, Path(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
_ServerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9:_-]{1,96}$")]
_ToolName = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.:/-]{1,128}$")]
_PluginId = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]


def _plugin_view(record: PluginRecord, catalog: PluginCatalog) -> PluginView:
    return PluginView(
        id=record.id,
        name=record.name,
        description=record.description,
        version=record.version,
        enabled=record.error is None and catalog.plugin_enabled(record.id),
        error=record.error,
        skills=[skill.name for skill in record.skills],
        connectors=[server.name for server in record.servers],
    )


def extensions_router(
    *,
    skills: SkillBrowser,
    mcp_servers: MCPServerService | None,
    plugins: PluginCatalog | None,
    identity: PrincipalDependency,
    operator: PrincipalDependency | None,
) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.get("/skills/{name}", response_model=SkillDetailView)
    async def skill_detail(
        name: _SkillName, principal: Annotated[TenantPrincipal, Depends(identity)]
    ):
        return await skills.detail(principal, name)

    if operator is None:
        return router

    @router.patch("/skills/{name}", response_model=SkillView)
    def toggle_skill(
        name: _SkillName,
        body: SkillToggle,
        principal: Annotated[TenantPrincipal, Depends(operator)],
    ):
        return skills.set_enabled(principal, name, body.enabled)

    if mcp_servers is not None:

        @router.get("/connectors/servers", response_model=list[ConnectorServerView])
        def list_servers(principal: Annotated[TenantPrincipal, Depends(operator)]):
            return mcp_servers.list_servers(principal)

        @router.post("/connectors/servers", status_code=201, response_model=ConnectorServerView)
        def create_server(
            body: ConnectorServerInput, principal: Annotated[TenantPrincipal, Depends(operator)]
        ):
            return mcp_servers.create(body.model_dump())

        @router.put("/connectors/servers/{server_id}", response_model=ConnectorServerView)
        def update_server(
            server_id: _ServerId,
            body: ConnectorServerUpdate,
            principal: Annotated[TenantPrincipal, Depends(operator)],
        ):
            return mcp_servers.update(
                server_id,
                body.model_dump(),
                fields=set(body.model_fields_set),
            )

        @router.delete("/connectors/servers/{server_id}", status_code=204)
        def delete_server(
            server_id: _ServerId, principal: Annotated[TenantPrincipal, Depends(operator)]
        ) -> None:
            mcp_servers.delete(server_id)

        @router.post("/connectors/servers/{server_id}/test", response_model=ConnectorServerView)
        async def test_server(
            server_id: _ServerId, principal: Annotated[TenantPrincipal, Depends(operator)]
        ):
            return await mcp_servers.test(server_id, principal)

        @router.post("/connectors/servers/{server_id}/tools/{tool_name}/call")
        async def call_tool(
            server_id: _ServerId,
            tool_name: _ToolName,
            body: ConnectorCall,
            principal: Annotated[TenantPrincipal, Depends(operator)],
        ):
            return await mcp_servers.call(server_id, tool_name, body.arguments, principal)

    if plugins is not None:

        @router.get("/plugins", response_model=list[PluginView])
        def list_plugins(principal: Annotated[TenantPrincipal, Depends(operator)]):
            return [_plugin_view(record, plugins) for record in plugins.list_plugins()]

        @router.post("/plugins/rescan", response_model=list[PluginView])
        def rescan_plugins(principal: Annotated[TenantPrincipal, Depends(operator)]):
            return [_plugin_view(record, plugins) for record in plugins.reload()]

        @router.patch("/plugins/{plugin_id}", response_model=PluginView)
        def toggle_plugin(
            plugin_id: _PluginId,
            body: PluginToggle,
            principal: Annotated[TenantPrincipal, Depends(operator)],
        ):
            record = plugins.set_enabled(plugin_id, body.enabled)
            return _plugin_view(record, plugins)

    return router
