from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.errors import error_response
from app.db.session import check_database

router = APIRouter(prefix="/api/v1")


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness(request: Request) -> JSONResponse:
    try:
        await check_database(request.app.state.engine)
    except Exception:
        return error_response(request, 503, "database_unavailable", "Database unavailable")
    return JSONResponse(content={"status": "ok"})
