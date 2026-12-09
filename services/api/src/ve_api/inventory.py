"""The producers' HTTP surface: ``POST /v1/inventory``.

Only the two official producers hold a credential for it; AI agents do not. Reads for the
dashboard are in ``inventory_owner``.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from ve_api.inventory_auth import CurrentProducer
from ve_api.inventory_models import RegisterRequest, RegisterResult
from ve_api.inventory_register import register
from ve_orchestrator.execution.transitions import utcnow

router = APIRouter(prefix="/v1/inventory", tags=["inventory"])


@router.post("", response_model=RegisterResult)
def register_item(
    body: RegisterRequest, producer: CurrentProducer, request: Request, response: Response
) -> RegisterResult:
    """Register a package revision and any events a producer has about it."""
    with request.app.state.engine.begin() as conn:
        result = register(conn, producer, body, utcnow())
    if result.result == "created":
        response.status_code = 201
    return result
