"""Fault-injection REST API for the standalone simulator (port 8100)."""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from ..catalog import POINTS
from .model import UnknownFault
from .service import SimulatorService


class InjectIn(BaseModel):
    type: str = Field(max_length=40)
    target: str = Field(max_length=64)
    note: str | None = Field(default=None, max_length=200)


def create_sim_app(service: SimulatorService, token: str | None) -> FastAPI:
    import asyncio

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(service.run())
        try:
            yield
        finally:
            service.stop()
            task.cancel()

    app = FastAPI(title="RackAlert Simulator", lifespan=lifespan)

    def authz(x_simulator_token: str | None = Header(default=None)) -> None:
        if token and not hmac.compare_digest(x_simulator_token or "", token):
            raise HTTPException(401, "invalid simulator token")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "connected": service.connected, "published": service.published}

    @app.get("/points")
    def points() -> list[dict]:
        snap = service.model.snapshot()["values"]
        return [
            {
                "id": p.id,
                "asset": p.asset,
                "area": p.area,
                "units": p.units,
                "value": round(snap[p.id], 3),
            }
            for p in POINTS
        ]

    @app.get("/faults/catalog")
    def catalog() -> list[dict]:
        return service.model.fault_catalog()

    @app.get("/faults")
    def faults() -> list[dict]:
        return [vars(f) for f in service.model.faults.values()]

    @app.post("/faults", status_code=201, dependencies=[Depends(authz)])
    def inject(body: InjectIn) -> dict:
        try:
            return vars(service.inject(body.type, body.target, body.note))
        except UnknownFault as e:
            raise HTTPException(422, str(e)) from None

    @app.delete("/faults/{fault_id}", dependencies=[Depends(authz)])
    def clear(fault_id: str) -> dict:
        try:
            return vars(service.clear(fault_id))
        except UnknownFault as e:
            raise HTTPException(404, str(e)) from None

    @app.delete("/faults", dependencies=[Depends(authz)])
    def clear_all() -> dict:
        return {"cleared": service.clear_all()}

    return app
