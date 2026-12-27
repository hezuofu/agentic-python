from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.services.config import ConfigError, ConfigStore

_Category = Annotated[str, Path(pattern="^[a-z]+$")]
_Key = Annotated[str, Path(pattern=r"^[^\s].{0,127}$")]


def config_router(store: ConfigStore, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/config")

    @router.get("/{category}")
    def get_category(
        category: _Category,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> dict[str, Any]:
        try:
            return store.get(category)
        except ConfigError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    @router.put("/{category}")
    def put_category(
        category: _Category,
        values: dict[str, Any],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> dict[str, Any]:
        try:
            return store.put(category, values)
        except ConfigError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    @router.delete("/{category}/{key}", status_code=204)
    def delete_key(
        category: _Category,
        key: _Key,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> None:
        try:
            store.delete(category, key)
        except ConfigError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    return router
