"""Regression: collecting the live E2E module must not leak service URLs (LL-20261130-03)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
E2E_MODULE = ROOT / "tests" / "v2-api-e2e" / "test_semantic_gateway_e2e.py"
PROBED_KEYS = ("REDIS_URL", "POSTGRES_URL", "AGENT_TYPE", "MAS_AGENT_TYPE", "MAS_V2_MODE")

_PROBE = """
import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location("e2e_probe", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(json.dumps({key: os.environ.get(key) for key in sys.argv[2:]}))
"""


def _import_e2e_module(overrides: dict[str, str]) -> dict[str, str | None]:
    env = {key: value for key, value in os.environ.items() if key not in PROBED_KEYS}
    env.update(overrides)
    env["PYTHON_DOTENV_DISABLED"] = "1"
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, str(E2E_MODULE), *PROBED_KEYS],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.unit
def test_import_leaves_unset_service_urls_unset() -> None:
    after = _import_e2e_module({})

    assert after == {key: None for key in PROBED_KEYS}


@pytest.mark.unit
def test_import_preserves_explicit_loopback_environment() -> None:
    explicit = {
        "REDIS_URL": "redis://127.0.0.1:6391/0",
        "POSTGRES_URL": "postgresql://yaam@127.0.0.1:1/yaam",
        "AGENT_TYPE": "probe",
        "MAS_AGENT_TYPE": "probe",
    }

    after = _import_e2e_module(explicit)

    assert after == {**explicit, "MAS_V2_MODE": None}
