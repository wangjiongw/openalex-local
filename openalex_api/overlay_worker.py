"""Immutable overlay ingest job queue and single-writer background worker.

Mirrors exports.py + export-worker: HTTP handlers validate inputs and enqueue
immutable job plans (202 Accepted); this single-writer worker (or offline CLI
holding the same overlay-writer.lock) executes ClickHouse oa_overlay and
Manticore oa_overlay_works_rt mutations sequentially.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import io
import json
import logging
import os
import re
import signal
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from . import config as _config_mod, overlay_store, search_versions
from .backend import Backend
from .config import atomic_json, config, read_generation
from .ingest import lock
from .manticore_engine import Client as ManticoreClient

LOG = logging.getLogger(__name__)
STOP = threading.Event()

VALID_BATCH_KINDS = frozenset({"meta_delta", "lithub_enrichment"})
MAX_INLINE_RECORDS = 200
_JOB_ID_RE = re.compile(r"^[a-f0-9]{32}$")


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def overlay_root() -> Path:
    return _config_mod.ROOT / "var/overlay"


def jobs_root() -> Path:
    return overlay_root() / "jobs"


def job_dir(job_id: str) -> Path:
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        raise ValueError("invalid overlay job_id")
    return jobs_root() / job_id


def _idempotency_path(key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return overlay_root() / "idempotency" / f"{digest}.json"


def _writer_lock_path() -> Path:
    return _config_mod.ROOT / "var/run/overlay-writer.lock"


def _read_json(path: Path, *, retries: tuple[float, ...] = (0.05, 0.15, 0.3)) -> dict[str, Any]:
    for attempt in range(len(retries) + 1):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            if attempt == len(retries):
                raise
            time.sleep(retries[attempt])
    raise FileNotFoundError(str(path))


def get_job(job_id: str) -> dict[str, Any]:
    jdir = job_dir(job_id)
    if not jdir.is_dir():
        raise FileNotFoundError("overlay job not found")
    # Shared filesystems can briefly hide state.json during atomic os.replace.
    return _read_json(jdir / "state.json")


def list_jobs(offset: int = 0, limit: int = 25) -> dict[str, Any]:
    root = jobs_root()
    if not root.is_dir():
        return {"count": 0, "results": []}
    paths = sorted(root.glob("*/state.json"), key=lambda p: p.parent.name, reverse=True)
    items = []
    for p in paths[offset : offset + limit]:
        try:
            items.append(_read_json(p))
        except (OSError, ValueError):
            pass
    return {"count": len(paths), "results": items}


def validate_handoff_manifest_path(
    manifest_path: str | Path,
    *,
    expected_sha256: str | None = None,
    check_allowlist: bool = True,
) -> tuple[Path, Path, dict[str, Any], str]:
    """Validate manifest path against allowed_handoff_roots, symlink escapes, and SHA256."""
    if not manifest_path or not isinstance(manifest_path, (str, Path)):
        raise ValueError("manifest_path is required")
    raw_str = str(manifest_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError("invalid manifest_path")

    raw_path = Path(raw_str)
    if not raw_path.is_absolute():
        raise ValueError("manifest_path must be an absolute path")

    try:
        resolved = raw_path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError("handoff manifest does not exist") from exc
    if not resolved.is_file():
        raise ValueError("manifest_path must point to a regular file")

    allowed_resolved: list[Path] = []
    if check_allowlist:
        ocfg = overlay_store.overlay_config()
        roots = ocfg.get("allowed_handoff_roots") or []
        if not roots:
            raise ValueError("overlay allowed_handoff_roots is not configured")
        for r in roots:
            try:
                allowed_resolved.append(Path(r).expanduser().resolve())
            except OSError:
                continue
        if not any(resolved.is_relative_to(r) for r in allowed_resolved):
            raise ValueError("manifest_path is outside allowed_handoff_roots")

    actual_sha = _sha256_file(resolved)
    if expected_sha256 is not None:
        exp = str(expected_sha256).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", exp):
            raise ValueError("expected_sha256 must be a 64-char hex digest")
        if actual_sha != exp:
            raise ValueError("manifest SHA256 mismatch")

    try:
        manifest = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("handoff manifest is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise ValueError("handoff manifest must be a JSON object")

    records_file = str(manifest.get("records_file") or "").strip()
    if not records_file or "/" in records_file or "\\" in records_file or records_file in (".", ".."):
        raise ValueError("manifest records_file must be a plain filename")

    records_raw = resolved.parent / records_file
    try:
        records_resolved = records_raw.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError("manifest records_file does not exist") from exc
    if not records_resolved.is_file() or not records_resolved.is_relative_to(resolved.parent):
        raise ValueError("manifest records_file escapes batch directory")
    if check_allowlist and not any(records_resolved.is_relative_to(r) for r in allowed_resolved):
        raise ValueError("manifest records_file escapes allowed_handoff_roots")

    rec_sha = manifest.get("records_sha256")
    if rec_sha:
        if _sha256_file(records_resolved) != str(rec_sha).strip().lower():
            raise ValueError("records_file SHA256 does not match manifest records_sha256")

    return resolved, records_resolved, manifest, actual_sha


def _check_idempotency(idempotency_key: str | None) -> dict[str, Any] | None:
    if not idempotency_key:
        return None
    p = _idempotency_path(idempotency_key)
    if not p.is_file():
        return None
    try:
        ref = _read_json(p)
        existing = get_job(ref["job_id"])
        if existing.get("status") in ("queued", "running", "committed"):
            return dict(existing, deduplicated=True)
    except (OSError, ValueError, KeyError, FileNotFoundError):
        pass
    return None


def _save_idempotency(idempotency_key: str | None, job_id: str) -> None:
    if not idempotency_key:
        return
    atomic_json(_idempotency_path(idempotency_key), {"idempotency_key": idempotency_key, "job_id": job_id, "created_at": _utc_now()})


def _new_job_id() -> str:
    return f"{time.time_ns():016x}" + uuid.uuid4().hex[16:]


def enqueue_handoff_batch(payload: dict[str, Any], *, check_allowlist: bool = True) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    allowed_fields = {"mode", "batch_kind", "source", "manifest_path", "expected_sha256", "idempotency_key"}
    if set(payload) - allowed_fields:
        raise ValueError("unsupported overlay batch fields: " + ", ".join(sorted(set(payload) - allowed_fields)))
    mode = str(payload.get("mode") or "handoff_manifest").strip()
    if mode != "handoff_manifest":
        raise ValueError("mode must be handoff_manifest")
    batch_kind = str(payload.get("batch_kind") or "meta_delta").strip()
    if batch_kind not in VALID_BATCH_KINDS:
        raise ValueError("batch_kind must be meta_delta or lithub_enrichment")

    idem = payload.get("idempotency_key")
    if idem is not None:
        if not isinstance(idem, str) or not idem.strip() or len(idem) > 512:
            raise ValueError("idempotency_key must be a non-empty string up to 512 chars")
        idem = idem.strip()

    manifest_resolved, records_resolved, manifest, manifest_sha = validate_handoff_manifest_path(
        payload.get("manifest_path", ""),
        expected_sha256=payload.get("expected_sha256"),
        check_allowlist=check_allowlist,
    )

    if idem:
        existing = _check_idempotency(idem)
        if existing is not None:
            return existing

    source = str(payload.get("source") or manifest.get("source") or "unknown").strip() or "unknown"
    batch_id = str(manifest.get("batch_id") or manifest_resolved.parent.name).strip()
    job_id = _new_job_id()
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, mode=0o700)

    plan = {
        "schema": 1,
        "job_id": job_id,
        "mode": "handoff_manifest",
        "batch_kind": batch_kind,
        "source": source,
        "batch_id": batch_id,
        "manifest_path": str(manifest_resolved),
        "records_path": str(records_resolved),
        "manifest_sha256": manifest_sha,
        "records_sha256": str(manifest.get("records_sha256") or ""),
        "declared_record_count": int(manifest.get("record_count") or 0),
        "idempotency_key": idem or "",
        "created_at": _utc_now(),
    }
    state = {
        "job_id": job_id,
        "mode": "handoff_manifest",
        "batch_kind": batch_kind,
        "source": source,
        "batch_id": batch_id,
        "manifest_sha256": manifest_sha,
        "idempotency_key": idem or "",
        "status": "queued",
        "created_at": plan["created_at"],
        "updated_at": plan["created_at"],
        "committed_at": None,
        "inserted": 0,
        "updated": 0,
        "promoted": 0,
        "suppressed_base": 0,
        "enrichments_upserted": 0,
        "skipped_invalid": 0,
        "error": None,
    }
    atomic_json(jdir / "plan.json", plan)
    atomic_json(jdir / "state.json", state)
    _save_idempotency(idem, job_id)
    return state


def enqueue_records_batch(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    allowed_fields = {"batch_kind", "source", "idempotency_key", "records"}
    if set(payload) - allowed_fields:
        raise ValueError("unsupported overlay records fields: " + ", ".join(sorted(set(payload) - allowed_fields)))
    batch_kind = str(payload.get("batch_kind") or "meta_delta").strip()
    if batch_kind not in VALID_BATCH_KINDS:
        raise ValueError("batch_kind must be meta_delta or lithub_enrichment")
    records = payload.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("records must be a non-empty list")
    if len(records) > MAX_INLINE_RECORDS:
        raise ValueError(f"records exceeds inline limit of {MAX_INLINE_RECORDS}; use /v1/overlay/batches")
    if any(not isinstance(item, dict) for item in records):
        raise ValueError("each item in records must be a JSON object")

    idem = payload.get("idempotency_key")
    if idem is not None:
        if not isinstance(idem, str) or not idem.strip() or len(idem) > 512:
            raise ValueError("idempotency_key must be a non-empty string up to 512 chars")
        idem = idem.strip()
        existing = _check_idempotency(idem)
        if existing is not None:
            return existing

    source = str(payload.get("source") or "direct_api").strip() or "direct_api"
    job_id = _new_job_id()
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, mode=0o700)

    inbox_dir = overlay_root() / "inbox" / job_id
    inbox_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    rec_path = inbox_dir / "records.jsonl.gz"
    tmp_path = inbox_dir / ".records.jsonl.gz.part"
    with gzip.open(tmp_path, "wt", encoding="utf-8") as fp:
        for item in records:
            fp.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, rec_path)
    rec_sha = _sha256_file(rec_path)

    now = _utc_now()
    plan = {
        "schema": 1,
        "job_id": job_id,
        "mode": "inline_records",
        "batch_kind": batch_kind,
        "source": source,
        "batch_id": job_id,
        "manifest_path": "",
        "records_path": str(rec_path),
        "manifest_sha256": rec_sha,
        "records_sha256": rec_sha,
        "declared_record_count": len(records),
        "idempotency_key": idem or "",
        "created_at": now,
    }
    state = {
        "job_id": job_id,
        "mode": "inline_records",
        "batch_kind": batch_kind,
        "source": source,
        "batch_id": job_id,
        "manifest_sha256": rec_sha,
        "idempotency_key": idem or "",
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "committed_at": None,
        "inserted": 0,
        "updated": 0,
        "promoted": 0,
        "suppressed_base": 0,
        "enrichments_upserted": 0,
        "skipped_invalid": 0,
        "error": None,
    }
    atomic_json(jdir / "plan.json", plan)
    atomic_json(jdir / "state.json", state)
    _save_idempotency(idem, job_id)
    return state


def enqueue_compact(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = payload or {}
    if not isinstance(body, dict):
        raise ValueError("compact request must be a JSON object")
    if set(body) - {"idempotency_key", "reason"}:
        raise ValueError("unsupported compact request fields")
    idem = body.get("idempotency_key")
    if idem is not None:
        if not isinstance(idem, str) or not idem.strip() or len(idem) > 512:
            raise ValueError("idempotency_key must be a non-empty string up to 512 chars")
        idem = idem.strip()
        existing = _check_idempotency(idem)
        if existing is not None:
            return existing

    job_id = _new_job_id()
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, mode=0o700)
    now = _utc_now()
    plan = {
        "schema": 1,
        "job_id": job_id,
        "mode": "compact",
        "batch_kind": "compact",
        "source": "maintenance",
        "reason": str(body.get("reason") or "manual"),
        "idempotency_key": idem or "",
        "created_at": now,
    }
    state = {
        "job_id": job_id,
        "mode": "compact",
        "batch_kind": "compact",
        "source": "maintenance",
        "idempotency_key": idem or "",
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "committed_at": None,
        "error": None,
    }
    atomic_json(jdir / "plan.json", plan)
    atomic_json(jdir / "state.json", state)
    _save_idempotency(idem, job_id)
    return state


def iter_jsonl_records(path: Path) -> Iterator[dict[str, Any]]:
    """Stream JSONL objects from .jsonl.zst, .jsonl.gz, or plain .jsonl."""
    p = Path(path)
    name = p.name.lower()
    if name.endswith(".zst") or name.endswith(".zstd"):
        try:
            import zstandard
        except ImportError as exc:
            raise RuntimeError(
                "zstandard package is required to read .zst handoff files; install zstandard>=0.22"
            ) from exc
        dctx = zstandard.ZstdDecompressor()
        with p.open("rb") as raw_fp:
            with dctx.stream_reader(raw_fp) as reader:
                text_stream = io.TextIOWrapper(reader, encoding="utf-8")
                for line in text_stream:
                    s = line.strip()
                    if not s:
                        continue
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        yield obj
    elif name.endswith(".gz"):
        with gzip.open(p, "rt", encoding="utf-8") as fp:
            for line in fp:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if isinstance(obj, dict):
                    yield obj
    else:
        with p.open("rt", encoding="utf-8") as fp:
            for line in fp:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if isinstance(obj, dict):
                    yield obj


def _active_search_context() -> tuple[str | None, str, bool]:
    """Return (base_generation, physical_layout, use_manticore)."""
    base_gen = None
    layout = "native_v2"
    use_mc = False
    try:
        active_p = _config_mod.ROOT / "var/active.json"
        if active_p.exists():
            base_gen = json.loads(active_p.read_text(encoding="utf-8")).get("generation")
            if base_gen:
                meta = search_versions.attach(read_generation(base_gen))
                sb = meta.get("_search_build") or {}
                if sb.get("engine") == "manticore":
                    use_mc = True
                    layout = str(sb.get("physical_layout") or "native_v2")
    except Exception:
        pass
    return base_gen, layout, use_mc


def process_job(
    job_id: str,
    *,
    backend: Backend | None = None,
    mc_client: Any = None,
    use_manticore: bool | None = None,
) -> dict[str, Any]:
    """Execute a single queued overlay job under the exclusive overlay-writer.lock."""
    jdir = job_dir(job_id)
    with lock(_writer_lock_path()):
        state = get_job(job_id)
        if state.get("status") == "committed":
            return state
        plan = _read_json(jdir / "plan.json")
        state.update(
            status="running",
            host=socket.gethostname(),
            updated_at=_utc_now(),
            error=None,
        )
        atomic_json(jdir / "state.json", state)

        base_gen, layout, active_mc = _active_search_context()
        want_mc = active_mc if use_manticore is None else bool(use_manticore)
        owns_b = backend is None
        owns_mc = mc_client is None and want_mc
        b = backend or Backend(writer=True)
        mc = mc_client if mc_client is not None else (ManticoreClient(timeout=120) if want_mc else None)
        try:
            mode = plan.get("mode")
            if mode == "compact":
                result = overlay_store.compact(
                    b,
                    mc,
                    layout=layout,
                    base_generation=base_gen,
                )
                now = _utc_now()
                state.update(
                    status="committed",
                    committed_at=now,
                    updated_at=now,
                    compacted_at=result["compacted_at"],
                    optimized_tables=result["optimized_tables"],
                    manticore_compacted=result["manticore_compacted"],
                    overlay_generation=result["overlay_state"]["overlay_generation"],
                )
                atomic_json(jdir / "state.json", state)
                return state

            records_path = Path(plan["records_path"])
            if not records_path.is_file():
                raise FileNotFoundError(f"overlay records file missing: {records_path}")
            if plan.get("records_sha256"):
                if _sha256_file(records_path) != plan["records_sha256"]:
                    raise RuntimeError("records file checksum changed before worker execution")

            batch_kind = plan["batch_kind"]
            source = plan.get("source") or "unknown"
            batch_id = plan.get("batch_id") or job_id

            inserted = updated = promoted = suppressed_base = enrichments_upserted = skipped_invalid = 0
            latest_date = ""
            chunk: list[dict[str, Any]] = []
            chunk_size = 500 if batch_kind == "meta_delta" else 1000

            def _flush(items: list[dict[str, Any]]) -> None:
                nonlocal inserted, updated, promoted, suppressed_base, enrichments_upserted, skipped_invalid, latest_date
                if not items:
                    return
                if batch_kind == "meta_delta":
                    res = overlay_store.ingest_meta_delta_records(
                        b,
                        mc,
                        items,
                        source=source,
                        batch_id=batch_id,
                        base_generation=base_gen,
                        layout=layout,
                        batch_chunk=chunk_size,
                    )
                    inserted += res["inserted"]
                    updated += res["updated"]
                    promoted += res["promoted"]
                    suppressed_base += res["suppressed_base"]
                    skipped_invalid += res["skipped_invalid"]
                    if res["latest_record_date"] > latest_date:
                        latest_date = res["latest_record_date"]
                else:
                    res = overlay_store.ingest_lithub_enrichment_records(
                        b,
                        items,
                        batch_chunk=chunk_size,
                    )
                    enrichments_upserted += res["enrichments_upserted"]
                    skipped_invalid += res["skipped_invalid"]

            for rec in iter_jsonl_records(records_path):
                chunk.append(rec)
                if len(chunk) >= chunk_size:
                    _flush(chunk)
                    chunk = []
            if chunk:
                _flush(chunk)

            committed_at = _utc_now()
            receipt = {
                "job_id": job_id,
                "idempotency_key": plan.get("idempotency_key") or "",
                "batch_kind": batch_kind,
                "source": source,
                "manifest_sha256": plan.get("manifest_sha256") or "",
                "status": "committed",
                "inserted": inserted,
                "updated": updated,
                "promoted": promoted,
                "suppressed_base": suppressed_base,
                "enrichments_upserted": enrichments_upserted,
                "skipped_invalid": skipped_invalid,
                "committed_at": committed_at,
            }
            overlay_store.record_batch_receipt(b, receipt)
            if batch_kind == "meta_delta":
                overlay_store.update_watermark(
                    b,
                    source=source,
                    batch_id=batch_id,
                    latest_record_date=latest_date,
                    added_count=inserted + updated,
                )
            else:
                overlay_store.update_watermark(
                    b,
                    source="lithub_enrichment",
                    batch_id=batch_id,
                    latest_record_date=committed_at[:10],
                    added_count=enrichments_upserted,
                )
            active_state = overlay_store.refresh_active_pointer(
                b,
                layout=layout,
                base_generation=base_gen,
            )
            state.update(
                status="committed",
                committed_at=committed_at,
                updated_at=committed_at,
                inserted=inserted,
                updated=updated,
                promoted=promoted,
                suppressed_base=suppressed_base,
                enrichments_upserted=enrichments_upserted,
                skipped_invalid=skipped_invalid,
                overlay_generation=active_state["overlay_generation"],
                error=None,
            )
            atomic_json(jdir / "state.json", state)
            LOG.info(
                "overlay job committed job_id=%s kind=%s source=%s inserted=%d updated=%d promoted=%d enrichments=%d skipped=%d",
                job_id,
                batch_kind,
                source,
                inserted,
                updated,
                promoted,
                enrichments_upserted,
                skipped_invalid,
            )
            return state
        except Exception as exc:
            LOG.exception("overlay job failed job_id=%s", job_id)
            state.update(
                status="failed",
                updated_at=_utc_now(),
                error=f"{type(exc).__name__}: {exc}"[:1000],
            )
            atomic_json(jdir / "state.json", state)
            return state
        finally:
            if owns_b:
                b.close()
            if owns_mc and mc is not None:
                mc.close()


def process_pending_once(
    *,
    backend: Backend | None = None,
    mc_client: Any = None,
    use_manticore: bool | None = None,
    include_running: bool = False,
) -> list[dict[str, Any]]:
    """Process all pending queued jobs in FIFO order."""
    root = jobs_root()
    if not root.is_dir():
        return []
    wanted_states = {"queued", "running"} if include_running else {"queued"}
    processed: list[dict[str, Any]] = []
    for st_file in sorted(root.glob("*/state.json"), key=lambda p: p.parent.name):
        if STOP.is_set():
            break
        try:
            st = _read_json(st_file)
        except (OSError, ValueError):
            continue
        if st.get("status") in wanted_states:
            processed.append(
                process_job(
                    st_file.parent.name,
                    backend=backend,
                    mc_client=mc_client,
                    use_manticore=use_manticore,
                )
            )
    return processed


def ingest_manifest_cli(
    manifest_path: str | Path,
    *,
    batch_kind: str | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Offline CLI entrypoint sharing overlay-writer.lock with the background worker."""
    mp = Path(manifest_path).expanduser().resolve()
    if not mp.is_file():
        raise FileNotFoundError(f"manifest not found: {mp}")
    mdata = json.loads(mp.read_text(encoding="utf-8"))
    src = str(source or mdata.get("source") or "unknown").strip()
    kind = str(batch_kind or ("lithub_enrichment" if src == "lithub_enrichment" else "meta_delta")).strip()
    msha = _sha256_file(mp)
    batch_id = str(mdata.get("batch_id") or mp.parent.name).strip()
    job = enqueue_handoff_batch(
        {
            "mode": "handoff_manifest",
            "batch_kind": kind,
            "source": src,
            "manifest_path": str(mp),
            "expected_sha256": msha,
            "idempotency_key": f"cli:{kind}:{src}:{batch_id}:{msha[:16]}",
        },
        check_allowlist=False,
    )
    if job.get("status") == "committed":
        return job
    return process_job(job["job_id"])


def compact_cli() -> dict[str, Any]:
    job = enqueue_compact({"reason": "cli"})
    return process_job(job["job_id"])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    STOP.clear()

    def _stop(signum=None, frame=None):
        STOP.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    LOG.info("overlay-worker started workspace=%s", _config_mod.ROOT)
    # Recover any interrupted running job once on startup under the exclusive lock.
    first_pass = True
    while not STOP.is_set():
        try:
            process_pending_once(include_running=first_pass)
            first_pass = False
        except Exception:
            LOG.exception("overlay-worker loop error")
        STOP.wait(1.0)
    LOG.info("overlay-worker stopped gracefully")


if __name__ == "__main__":
    main()
