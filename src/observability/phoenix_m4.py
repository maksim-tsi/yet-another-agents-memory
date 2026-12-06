"""Strict Phoenix writer and reader settings for the M4 research launcher."""

from __future__ import annotations

import os
import re
import ssl
from datetime import datetime
from typing import Any

import httpx

M4_PROJECT = "yaam-m4"
_M4_HOST = "phoenix.lab.example.org"
_M4_ORIGIN = f"https://{_M4_HOST}"
_M4_TRACES = f"{_M4_ORIGIN}/v1/traces"
_M4_PROJECT_URL = f"{_M4_ORIGIN}/v1/projects/{M4_PROJECT}"


def m4_phoenix_requested() -> bool:
    """Recognize the reserved project that the lab launcher sets explicitly.

    The Phoenix host is shared by every lab project, so an endpoint on that host
    alone does not select the strict M4 scope.
    """
    return os.environ.get("PHOENIX_PROJECT_NAME") == M4_PROJECT


def m4_phoenix_settings(
    *, project: str | None = None, endpoint: str | None = None
) -> tuple[str, str]:
    """Require the explicit launcher scope and normalize its collector base URL."""
    if os.environ.get("PHOENIX_PROJECT_NAME") != M4_PROJECT or project not in (None, M4_PROJECT):
        raise ValueError("M4 Phoenix requires explicit PHOENIX_PROJECT_NAME=yaam-m4")

    collector = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    if (
        collector not in (_M4_ORIGIN, _M4_TRACES)
        or endpoint not in (None, _M4_ORIGIN, _M4_TRACES)
        or os.environ.get("PHOENIX_BASE_URL", _M4_ORIGIN) != _M4_ORIGIN
        or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", _M4_TRACES) != _M4_TRACES
    ):
        raise ValueError("M4 Phoenix requires the lab HTTPS /v1/traces endpoint")
    if not os.environ.get("PHOENIX_API_KEY") or not os.environ.get(
        "OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE"
    ):
        raise ValueError("M4 Phoenix requires launcher credentials and lab CA")
    return M4_PROJECT, _M4_TRACES


def _m4_get(url: str, *, params: dict[str, str | int] | None = None) -> httpx.Response:
    ca = ssl.create_default_context(cafile=os.environ["OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE"])
    with httpx.Client(verify=ca, follow_redirects=False, trust_env=False, timeout=10) as client:
        return client.get(
            url, params=params, headers={"Authorization": f"Bearer {os.environ['PHOENIX_API_KEY']}"},
        )


def check_m4_project() -> dict[str, Any]:
    """Check availability through the allowed project metadata route."""
    m4_phoenix_settings()
    response = _m4_get(_M4_PROJECT_URL)
    return {"ok": response.is_success, "status": response.status_code, "url": _M4_PROJECT_URL}


def read_m4_span(
    trace_id: str, span_id: str, *, start_time: datetime, end_time: datetime
) -> dict[str, Any] | None:
    """Read one exact span from yaam-m4 within the supplied time window."""
    m4_phoenix_settings()
    if not re.fullmatch("[0-9a-f]{32}", trace_id) or not re.fullmatch("[0-9a-f]{16}", span_id):
        raise ValueError("Invalid trace or span ID")
    if start_time.utcoffset() is None or end_time.utcoffset() is None or end_time <= start_time:
        raise ValueError("A bounded timezone-aware span interval is required")

    response = _m4_get(
        f"{_M4_PROJECT_URL}/spans",
        params={
            "trace_id": trace_id, "span_id": span_id, "limit": 2,
            "start_time": start_time.isoformat(), "end_time": end_time.isoformat(),
        },
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    for span in response.json()["data"]:
        context = span["context"]
        if context["trace_id"] == trace_id and context["span_id"] == span_id:
            return span
    return None
