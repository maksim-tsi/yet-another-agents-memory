"""Build only the three explicitly scoped replay routes for a private run."""

import logging
from pathlib import Path
from secrets import compare_digest

from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.v2_router import _get_state
from src.api.v2_schemas import CiarReplayBatchRequest, CiarReplayQueryRequest, ReplayIdentifier
from src.memory.services.ciar_replay import CiarReplayService, ReplayConflict, ReplayUnavailable

logger = logging.getLogger(__name__)


def _replay_http_error(exc: ReplayConflict | ReplayUnavailable | OSError) -> HTTPException:
    if isinstance(exc, ReplayConflict):
        return HTTPException(status_code=409, detail=str(exc))
    logger.warning("CIAR replay unavailable (%s)", type(exc).__name__)
    return HTTPException(status_code=503, detail="CIAR replay unavailable")


def create_replay_router(
    *, checkpoint: Path, project: str, sessions: frozenset[str], bearer: str
) -> APIRouter:
    if not project or not sessions or not bearer:
        raise ValueError("Replay requires a project, permitted sessions and a run credential")
    authorization = f"Bearer {bearer}".encode("ascii")

    def authenticate(request: Request) -> None:
        supplied = request.headers.get("authorization", "").encode("utf-8")
        if not compare_digest(supplied, authorization):
            raise HTTPException(status_code=401, detail="Unauthorized")

    router = APIRouter(prefix="/v2/memory/l2/replay", dependencies=[Depends(authenticate)])

    def service(request: Request, session: str) -> CiarReplayService:
        state = _get_state(request)
        if state.project_id != project or session not in sessions:
            raise HTTPException(status_code=403, detail="Outside replay grant")
        embedder = getattr(request.app.state, "replay_embedder", None)
        return CiarReplayService(state.memory_system, project, checkpoint, embedder=embedder)

    @router.post("")
    async def batch(request: Request, payload: CiarReplayBatchRequest) -> dict:
        try:
            return await service(request, payload.session_id).batch(
                payload.model_dump(mode="json", exclude_none=True)
            )
        except (ReplayConflict, ReplayUnavailable, OSError) as exc:
            raise _replay_http_error(exc) from exc

    @router.get("/{session_id}/receipts/{sequence}")
    async def receipt(request: Request, session_id: ReplayIdentifier, sequence: int) -> dict:
        replay = service(request, session_id)
        if 1 <= sequence <= 10000:
            try:
                saved = replay.batch_receipt(session_id, sequence)
            except (ReplayConflict, ReplayUnavailable, OSError) as exc:
                raise _replay_http_error(exc) from exc
            if saved is not None:
                return saved
        raise HTTPException(status_code=404, detail="Replay receipt missing")

    @router.post("/query")
    async def query(request: Request, payload: CiarReplayQueryRequest) -> dict:
        try:
            return await service(request, payload.session_id).query(
                payload.model_dump(mode="json", exclude_none=True)
            )
        except (ReplayConflict, ReplayUnavailable, OSError) as exc:
            raise _replay_http_error(exc) from exc

    return router
