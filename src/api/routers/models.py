from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.services.models import ModelStore, ModelStoreError

_ModelId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


def models_router(store: ModelStore, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/models")

    @router.get("/details")
    def list_details(
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[dict[str, Any]]:
        return store.details()

    @router.post("", status_code=201)
    def create(
        payload: dict[str, Any],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> dict[str, Any]:
        try:
            return store.upsert(payload)
        except ModelStoreError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    @router.patch("/{model_id}")
    def update(
        model_id: _ModelId,
        payload: dict[str, Any],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> dict[str, Any]:
        try:
            return store.upsert(payload, model_id=model_id)
        except ModelStoreError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    @router.delete("/{model_id}", status_code=204)
    def delete(
        model_id: _ModelId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> None:
        try:
            store.delete(model_id)
        except ModelStoreError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None

    return router
