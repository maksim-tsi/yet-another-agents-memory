"""The replay readback must confirm writes regardless of their CIAR score."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.memory.services.ciar_replay import CiarReplayService
from tests.memory.test_ciar_replay_batch import (  # noqa: F401
    BATCH_1,
    PROJECT,
    _payload,
    _runtime,
    private_root,
)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_readback_reads_without_ciar_floor(mocker, private_root: Path) -> None:  # noqa: F811
    rt = _runtime(mocker, "off")
    spy = mocker.spy(rt.l2, "query_by_session")
    service = CiarReplayService(rt.memory, PROJECT, private_root)

    receipt = await service.batch(_payload(1, BATCH_1))

    assert receipt["status"] == "success"
    readbacks = [call for call in spy.call_args_list if call.kwargs.get("limit") == 2049]
    assert readbacks, "the batch readback did not query L2"
    assert all(call.kwargs.get("min_ciar_score") == 0.0 for call in readbacks)
