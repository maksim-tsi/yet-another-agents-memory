"""Regression: explicit environment must win over .env in the test suite (LL-20261130-03)."""

from __future__ import annotations

import os

import pytest

from tests import conftest


@pytest.mark.unit
def test_dotenv_does_not_override_explicit_environment(tmp_path, monkeypatch) -> None:
    dotenv_file = tmp_path / "sample.env"
    dotenv_file.write_text(
        "REDIS_URL=redis://shared-lab-host:6379/0\nYAAM_DOTENV_PROBE=from-dotenv\n"
    )
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6391/0")
    monkeypatch.setenv("YAAM_DOTENV_PROBE", "placeholder")
    monkeypatch.delenv("YAAM_DOTENV_PROBE")  # registered for restore, now unset

    conftest._load_test_dotenv(str(dotenv_file))

    assert os.environ["REDIS_URL"] == "redis://127.0.0.1:6391/0"
    assert os.environ["YAAM_DOTENV_PROBE"] == "from-dotenv"
