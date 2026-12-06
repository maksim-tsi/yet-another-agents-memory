"""Tests for the CIAR natural extraction prompt selection (V2 default since 2026-12-03, V1 opt-out)."""

import pytest

from src.llm.client import LLMClient
from src.llm.providers.base import LLMResponse
from src.memory.engines.fact_extractor import FactExtractionError, FactExtractor
from src.memory.schemas.fact_extraction import (
    NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION,
    NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2,
)

ENV_NAME = "YAAM_CIAR_EXTRACTION_PROMPT"
REPLAY_NATURAL_METADATA = {
    "session_id": "ciar-session",
    "ciar_replay": True,
    "ciar_natural_revision": True,
}


def test_v2_starts_with_v1_and_is_longer():
    assert NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2.startswith(
        NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION
    )
    assert len(NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2) > len(
        NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION
    )


def test_v2_appended_section_is_bounded():
    appended = NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2[
        len(NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION) :
    ]
    assert len(appended) <= 900


@pytest.fixture
def llm_client(mocker):
    client = mocker.MagicMock(spec=LLMClient)
    client.generate = mocker.AsyncMock(
        return_value=LLMResponse(text='{"facts": []}', provider="test_provider")
    )
    return client


@pytest.fixture
def extractor(llm_client):
    return FactExtractor(llm_client=llm_client, model_name="test-model")


async def test_unset_env_uses_v2(extractor, llm_client, monkeypatch):
    monkeypatch.delenv(ENV_NAME, raising=False)

    await extractor.extract_facts("My salary is 9500 USD per month", metadata=REPLAY_NATURAL_METADATA)

    kwargs = llm_client.generate.call_args.kwargs
    assert kwargs["system_instruction"] == NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2


async def test_v1_env_uses_v1(extractor, llm_client, monkeypatch):
    monkeypatch.setenv(ENV_NAME, "v1")

    await extractor.extract_facts("My salary is 9500 USD per month", metadata=REPLAY_NATURAL_METADATA)

    kwargs = llm_client.generate.call_args.kwargs
    assert kwargs["system_instruction"] == NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION


async def test_v2_env_uses_v2(extractor, llm_client, monkeypatch):
    monkeypatch.setenv(ENV_NAME, "v2")

    await extractor.extract_facts("My salary is 9500 USD per month", metadata=REPLAY_NATURAL_METADATA)

    kwargs = llm_client.generate.call_args.kwargs
    assert kwargs["system_instruction"] == NATURAL_FACT_EXTRACTION_SYSTEM_INSTRUCTION_V2


async def test_invalid_env_raises_before_llm_call(extractor, llm_client, monkeypatch):
    monkeypatch.setenv(ENV_NAME, "v3")

    with pytest.raises(FactExtractionError) as exc_info:
        await extractor.extract_facts("My salary is 9500 USD per month", metadata=REPLAY_NATURAL_METADATA)

    # Replay extraction wraps the underlying error; the clear message is on the cause.
    assert ENV_NAME in str(exc_info.value.__cause__)
    assert "v3" in str(exc_info.value.__cause__)
    llm_client.generate.assert_not_called()
