"""REST CMMS / ERP provider backed by httpx.Client."""

from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from backend.app.cmms.base import CMMSSyncResult

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({408, 429})


def _extract_external_id(data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return None
    for key in ("external_id", "id", "work_order_id", "reservation_id"):
        val = data.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    nested = data.get("data")
    if isinstance(nested, dict):
        for key in ("external_id", "id", "work_order_id", "reservation_id"):
            val = nested.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    return None


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            for key in ("error", "message", "detail"):
                val = data.get(key)
                if val:
                    return str(val)[:300]
    except Exception:
        pass
    text = (resp.text or "").strip()
    if text:
        return text[:300]
    return f"HTTP {resp.status_code}"


class RestCMMSProvider:
    """HTTP/REST CMMS adapter using httpx.Client with idempotency and retry classification."""

    provider_name: str = "live"

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key.strip()
        self._timeout = float(timeout_seconds)
        self._transport = transport

    def __repr__(self) -> str:
        return (
            f"RestCMMSProvider(base_url={self._base_url!r}, "
            f"api_key={'***' if self._api_key else ''!r}, "
            f"timeout_seconds={self._timeout!r})"
        )

    def _build_headers(self, idempotency_key: str, correlation_id: str) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": idempotency_key,
            "X-Correlation-ID": correlation_id,
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _post(
        self,
        path: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        if not self._base_url:
            return CMMSSyncResult(
                ok=False,
                external_id=None,
                retryable=False,
                error="CMMS base_url is not configured.",
                status_code=None,
                provider=self.provider_name,
            )

        url = f"{self._base_url}{path}"
        headers = self._build_headers(idempotency_key=idempotency_key, correlation_id=correlation_id)

        client_kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        try:
            with httpx.Client(**client_kwargs) as client:
                resp = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning(
                "CMMS request timeout path=%s correlation_id=%s err_type=%s",
                path,
                correlation_id,
                type(exc).__name__,
            )
            return CMMSSyncResult(
                ok=False,
                external_id=None,
                retryable=True,
                error=f"CMMS request timed out ({type(exc).__name__}).",
                status_code=None,
                provider=self.provider_name,
            )
        except httpx.RequestError as exc:
            logger.warning(
                "CMMS network error path=%s correlation_id=%s err_type=%s",
                path,
                correlation_id,
                type(exc).__name__,
            )
            return CMMSSyncResult(
                ok=False,
                external_id=None,
                retryable=True,
                error=f"CMMS network error ({type(exc).__name__}).",
                status_code=None,
                provider=self.provider_name,
            )

        status = resp.status_code
        if 200 <= status < 300:
            external_id: Optional[str] = None
            try:
                external_id = _extract_external_id(resp.json())
            except Exception:
                external_id = None
            return CMMSSyncResult(
                ok=True,
                external_id=external_id,
                retryable=False,
                error=None,
                status_code=status,
                provider=self.provider_name,
            )

        detail = _extract_error_detail(resp)
        if status in _RETRYABLE_STATUS_CODES or status >= 500:
            logger.warning(
                "CMMS retryable HTTP error path=%s status=%s correlation_id=%s",
                path,
                status,
                correlation_id,
            )
            return CMMSSyncResult(
                ok=False,
                external_id=None,
                retryable=True,
                error=f"CMMS HTTP {status}: {detail}",
                status_code=status,
                provider=self.provider_name,
            )

        if 400 <= status < 500:
            logger.error(
                "CMMS permanent HTTP error path=%s status=%s correlation_id=%s",
                path,
                status,
                correlation_id,
            )
            return CMMSSyncResult(
                ok=False,
                external_id=None,
                retryable=False,
                error=f"CMMS HTTP {status}: {detail}",
                status_code=status,
                provider=self.provider_name,
            )

        return CMMSSyncResult(
            ok=False,
            external_id=None,
            retryable=True,
            error=f"CMMS unexpected HTTP {status}: {detail}",
            status_code=status,
            provider=self.provider_name,
        )

    def sync_work_order(
        self,
        wo_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        return self._post(
            "/work-orders",
            wo_payload,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )

    def reserve_spare_part(
        self,
        part_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        return self._post(
            "/spare-reservations",
            part_payload,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )
