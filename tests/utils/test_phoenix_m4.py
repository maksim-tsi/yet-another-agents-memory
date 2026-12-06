"""Unit tests for the strict M4 Phoenix scope (YAAM-REQ-0014, YAAM-REQ-0038)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

import src.llm.client as client_module
from src.observability import phoenix_m4

LAB_TRACES = "https://phoenix.lab.example.org/v1/traces"
LAB_ORIGIN = "https://phoenix.lab.example.org"
TRACE_ID = "f" * 32
SPAN_ID = "a" * 16
_ENV_KEYS = (
    "PHOENIX_PROJECT_NAME",
    "PHOENIX_COLLECTOR_ENDPOINT",
    "PHOENIX_BASE_URL",
    "PHOENIX_API_KEY",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE",
    "AGENT_TYPE",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


@pytest.fixture
def m4_env(clean_env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    clean_env.setenv("PHOENIX_PROJECT_NAME", phoenix_m4.M4_PROJECT)
    clean_env.setenv("PHOENIX_COLLECTOR_ENDPOINT", LAB_TRACES)
    clean_env.setenv("PHOENIX_API_KEY", "unit-test-placeholder")
    clean_env.setenv("OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE", "/nonexistent/lab-ca.pem")
    return clean_env


def _reset_phoenix_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "_PHOENIX_INITIALIZED", False)
    monkeypatch.setattr(client_module, "_PHOENIX_PROJECT_NAME", None)
    monkeypatch.setattr(client_module, "_PHOENIX_OWNED_TRACER_PROVIDER", None)


def _response(status: int, payload: dict | None = None) -> httpx.Response:
    request = httpx.Request("GET", f"{LAB_ORIGIN}/v1/projects/yaam-m4/spans")
    return httpx.Response(status, json=payload or {}, request=request)


@pytest.mark.unit
def test_lab_host_alone_does_not_select_m4_scope(clean_env: pytest.MonkeyPatch) -> None:
    for key in ("PHOENIX_COLLECTOR_ENDPOINT", "PHOENIX_BASE_URL", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        clean_env.setenv(key, LAB_TRACES)
    clean_env.setenv("PHOENIX_PROJECT_NAME", "mlm-mas-dev")

    assert phoenix_m4.m4_phoenix_requested() is False


@pytest.mark.unit
def test_reserved_project_selects_m4_scope(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("PHOENIX_PROJECT_NAME", phoenix_m4.M4_PROJECT)

    assert phoenix_m4.m4_phoenix_requested() is True


@pytest.mark.unit
@pytest.mark.parametrize("collector", [LAB_ORIGIN, LAB_TRACES])
def test_settings_accept_launcher_scope(m4_env: pytest.MonkeyPatch, collector: str) -> None:
    m4_env.setenv("PHOENIX_COLLECTOR_ENDPOINT", collector)

    assert phoenix_m4.m4_phoenix_settings() == (phoenix_m4.M4_PROJECT, LAB_TRACES)
    assert phoenix_m4.m4_phoenix_settings(project="yaam-m4", endpoint=LAB_TRACES) == (
        phoenix_m4.M4_PROJECT,
        LAB_TRACES,
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("env", "kwargs", "message"),
    [
        ({"PHOENIX_PROJECT_NAME": "other"}, {}, "PHOENIX_PROJECT_NAME"),
        ({}, {"project": "other"}, "PHOENIX_PROJECT_NAME"),
        ({"PHOENIX_COLLECTOR_ENDPOINT": "http://phoenix.lab.example.org/v1/traces"}, {}, "HTTPS"),
        ({"PHOENIX_COLLECTOR_ENDPOINT": "https://elsewhere.test/v1/traces"}, {}, "HTTPS"),
        ({}, {"endpoint": "https://elsewhere.test/v1/traces"}, "HTTPS"),
        ({"PHOENIX_BASE_URL": "https://elsewhere.test"}, {}, "HTTPS"),
        ({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://elsewhere.test/v1/traces"}, {}, "HTTPS"),
        ({"PHOENIX_API_KEY": ""}, {}, "credentials"),
        ({"OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE": ""}, {}, "credentials"),
    ],
)
def test_settings_reject_scope_violations(
    m4_env: pytest.MonkeyPatch, env: dict[str, str], kwargs: dict[str, str], message: str
) -> None:
    for key, value in env.items():
        m4_env.setenv(key, value)

    with pytest.raises(ValueError, match=message):
        phoenix_m4.m4_phoenix_settings(**kwargs)


@pytest.mark.unit
def test_read_span_returns_exact_match(m4_env: pytest.MonkeyPatch, mocker) -> None:
    other = {"context": {"trace_id": TRACE_ID, "span_id": "b" * 16}}
    wanted = {"context": {"trace_id": TRACE_ID, "span_id": SPAN_ID}, "name": "x"}
    get = mocker.patch.object(
        phoenix_m4, "_m4_get", return_value=_response(200, {"data": [other, wanted]})
    )
    start = datetime.now(UTC)

    assert phoenix_m4.read_m4_span(
        TRACE_ID, SPAN_ID, start_time=start, end_time=start + timedelta(seconds=2)
    ) == wanted
    url = get.call_args.args[0]
    assert url == f"{LAB_ORIGIN}/v1/projects/yaam-m4/spans"


@pytest.mark.unit
@pytest.mark.parametrize(("status", "payload"), [(404, None), (200, {"data": []})])
def test_read_span_absent(m4_env: pytest.MonkeyPatch, mocker, status: int, payload) -> None:
    mocker.patch.object(phoenix_m4, "_m4_get", return_value=_response(status, payload))
    start = datetime.now(UTC)

    assert (
        phoenix_m4.read_m4_span(TRACE_ID, SPAN_ID, start_time=start, end_time=start + timedelta(1))
        is None
    )


@pytest.mark.unit
def test_read_span_raises_on_server_error(m4_env: pytest.MonkeyPatch, mocker) -> None:
    mocker.patch.object(phoenix_m4, "_m4_get", return_value=_response(500))
    start = datetime.now(UTC)

    with pytest.raises(httpx.HTTPStatusError):
        phoenix_m4.read_m4_span(TRACE_ID, SPAN_ID, start_time=start, end_time=start + timedelta(1))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("trace_id", "span_id", "start", "end"),
    [
        ("F" * 32, SPAN_ID, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)),
        (TRACE_ID, "a" * 15, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)),
        (TRACE_ID, SPAN_ID, datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=UTC)),
        (TRACE_ID, SPAN_ID, datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
def test_read_span_rejects_unbounded_queries(
    m4_env: pytest.MonkeyPatch, mocker, trace_id: str, span_id: str, start, end
) -> None:
    get = mocker.patch.object(phoenix_m4, "_m4_get")

    with pytest.raises(ValueError):
        phoenix_m4.read_m4_span(trace_id, span_id, start_time=start, end_time=end)
    get.assert_not_called()


@pytest.mark.unit
def test_check_project_uses_project_route(m4_env: pytest.MonkeyPatch, mocker) -> None:
    mocker.patch.object(phoenix_m4, "_m4_get", return_value=_response(200, {}))

    assert phoenix_m4.check_m4_project() == {
        "ok": True,
        "status": 200,
        "url": f"{LAB_ORIGIN}/v1/projects/yaam-m4",
    }


@pytest.mark.unit
def test_other_project_on_lab_host_uses_standard_tracing(
    clean_env: pytest.MonkeyPatch, mocker
) -> None:
    _reset_phoenix_state(clean_env)
    clean_env.setenv("PHOENIX_COLLECTOR_ENDPOINT", LAB_TRACES)
    clean_env.setenv("PHOENIX_PROJECT_NAME", "mlm-mas-dev")
    mocker.patch.object(client_module, "_get_current_tracer_provider", return_value=object())
    mocker.patch.object(client_module, "_is_proxy_tracer_provider", return_value=True)
    mocker.patch.object(client_module, "_instrument_provider_sdks")
    register = mocker.patch.object(client_module, "_register_phoenix_tracer_provider")

    client_module.ensure_phoenix_instrumentation()

    assert register.call_args.kwargs["project_name"] == "mlm-mas-dev"
    assert register.call_args.kwargs["endpoint"] == LAB_TRACES


@pytest.mark.unit
def test_explicit_m4_init_fails_closed_without_launcher_credentials(
    clean_env: pytest.MonkeyPatch, mocker
) -> None:
    _reset_phoenix_state(clean_env)
    clean_env.setenv("PHOENIX_PROJECT_NAME", phoenix_m4.M4_PROJECT)
    clean_env.setenv("PHOENIX_COLLECTOR_ENDPOINT", LAB_TRACES)
    register = mocker.patch.object(client_module, "_register_phoenix_tracer_provider")

    with pytest.raises(ValueError, match="credentials"):
        client_module.ensure_phoenix_instrumentation()
    register.assert_not_called()
    assert client_module._PHOENIX_INITIALIZED is False


@pytest.mark.unit
@pytest.mark.parametrize("project", ["mlm-mas-dev", phoenix_m4.M4_PROJECT])
def test_importing_client_never_fails_on_phoenix_configuration(project: str) -> None:
    """Regression: the REST/MCP server imports the client before serving."""
    root = Path(__file__).resolve().parents[2]
    env = {key: value for key, value in os.environ.items() if key not in _ENV_KEYS}
    env.update({"PHOENIX_COLLECTOR_ENDPOINT": LAB_TRACES, "PHOENIX_PROJECT_NAME": project})

    result = subprocess.run(
        [sys.executable, "-c", "import src.llm.client"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
