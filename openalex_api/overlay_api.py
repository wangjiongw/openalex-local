"""HTTP ingestion and status endpoints for the permanent local Overlay (/v1/overlay/*).

Write and job-status routes enforce Fail-Closed X-Ingest-Key authentication
independently of the global read `auth_required` flag so anonymous read deployments
never expose overlay write endpoints.
"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader

from . import overlay_store, overlay_worker

ingest_key_scheme = APIKeyHeader(name="X-Ingest-Key", auto_error=False)

router = APIRouter(tags=["Overlay"])


def require_ingest_auth(
    request: Request,
    _key: str | None = Security(ingest_key_scheme),
) -> None:
    """Fail-closed write auth: disabled or empty keys -> 503; missing/wrong key -> 401."""
    ocfg = overlay_store.overlay_config()
    keys = ocfg.get("ingest_api_keys") or []
    if not ocfg.get("enabled") or not keys:
        raise HTTPException(
            status_code=503,
            detail="overlay ingest is disabled or unconfigured",
        )
    supplied = request.headers.get("x-ingest-key", "")
    if not supplied or not any(
        hmac.compare_digest(supplied.encode("utf-8"), k.encode("utf-8")) for k in keys
    ):
        raise HTTPException(status_code=401, detail="valid X-Ingest-Key required")


@router.get("/v1/overlay/status")
def overlay_status_endpoint(request: Request) -> dict[str, Any]:
    if set(request.query_params):
        raise HTTPException(422, "unsupported parameters: " + ", ".join(sorted(request.query_params)))
    return overlay_store.overlay_status()


@router.post(
    "/v1/overlay/batches",
    status_code=202,
    dependencies=[Depends(require_ingest_auth)],
)
def overlay_enqueue_batch(payload: dict[str, Any]) -> dict[str, Any]:
    return overlay_worker.enqueue_handoff_batch(payload, check_allowlist=True)


@router.post(
    "/v1/overlay/records",
    status_code=202,
    dependencies=[Depends(require_ingest_auth)],
)
def overlay_enqueue_records(payload: dict[str, Any]) -> dict[str, Any]:
    return overlay_worker.enqueue_records_batch(payload)


@router.get(
    "/v1/overlay/batches/{job_id}",
    dependencies=[Depends(require_ingest_auth)],
)
def overlay_batch_status(job_id: str) -> dict[str, Any]:
    try:
        return overlay_worker.get_job(job_id)
    except FileNotFoundError:
        raise HTTPException(404, "overlay batch job not found")


@router.post(
    "/v1/overlay/compact",
    status_code=202,
    dependencies=[Depends(require_ingest_auth)],
)
def overlay_compact_endpoint(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return overlay_worker.enqueue_compact(payload or {})
