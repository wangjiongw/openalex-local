"""Snapshot-only search API. OpenAlex JSON is returned without fabricating metadata."""

import asyncio, contextlib, copy, difflib, hmac, json, logging, threading, time, re
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, Query, Request, Security
from fastapi.security import APIKeyHeader
from .budget import DEADLINE
from fastapi.responses import JSONResponse, FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.convertors import StringConvertor, register_url_convertor
from pydantic import BaseModel, Field, ConfigDict
import httpx
from . import config as _config_mod, hot_cache, observability
from .config import ROOT, ENTITIES, config, active, read_generation
from .backend import Backend, BackendError, index, database
from .model import canonical_id, numeric_id, doi, normalize_title
from . import official, overlay_api, overlay_store, search_versions
from .query import (
    query,
    FIELDS,
    SEARCH_FIELDS,
    SORTS,
    GROUPS,
    fingerprint,
    encode_cursor,
    decode_cursor,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
LOG = logging.getLogger(__name__)
api_key_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)
app = FastAPI(
    dependencies=[Security(api_key_scheme)],
    title="Local OpenAlex",
    version=__import__("openalex_api").__version__,
    description="Search local OpenAlex snapshot records, authors, institutions and citation edges. Completeness is reported per generation; no upstream API calls.",
)
_authenticated_openapi = app.openapi


def deployment_openapi():
    schema = copy.deepcopy(_authenticated_openapi())
    if not config().get("auth_required", True):
        for path_str, operations in schema["paths"].items():
            if path_str.startswith("/v1/overlay/") and path_str != "/v1/overlay/status":
                continue
            for operation in operations.values():
                if isinstance(operation, dict):
                    operation.pop("security", None)
        schemes = schema.get("components", {}).get("securitySchemes")
        if isinstance(schemes, dict):
            schemes.pop("APIKeyHeader", None)
            if not schemes:
                schema["components"].pop("securitySchemes", None)
    return schema


app.openapi = deployment_openapi
clients = threading.local()
STATIC = Path(__file__).parent / "static"
app.mount("/assets", StaticFiles(directory=STATIC), name="assets")


class EntityConvertor(StringConvertor):
    regex = "|".join(ENTITIES)


register_url_convertor("openalex_entity", EntityConvertor())


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html")


def backend():
    if not hasattr(clients, "backend"):
        clients.backend = Backend()
    return clients.backend


def current_config():
    return config() if config is not _config_mod.config else _config_mod.cached_config()


def _cached_details(b, g, entity, keys):
    cap = int(current_config().get("hot_cache_entries", 2000))
    if isinstance(b, Backend) and cap > 0 and keys:
        return hot_cache.get_details(
            str(_config_mod.ROOT), g, entity, keys, cap,
            lambda missing: b.details(g, entity, missing),
        )
    return b.details(g, entity, keys)


def _cached_resolve_many(b, g, entity, scheme, values):
    cap = int(current_config().get("hot_cache_meta_entries", 8000))
    if isinstance(b, Backend) and cap > 0 and values:
        return hot_cache.get_resolve_many(
            str(_config_mod.ROOT), g, entity, scheme, values, cap,
            lambda missing: b.resolve_many(g, entity, scheme, missing),
        )
    return b.resolve_many(g, entity, scheme, values)


def _stat_sig(path: Path):
    try:
        st = path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def generation():
    try:
        import os

        pinned = os.environ.get("OPENALEX_GENERATION")
        pinned_build = os.environ.get("OPENALEX_SEARCH_BUILD")
        allow_sealed = bool(pinned and os.environ.get("OPENALEX_SEARCH_VALIDATION") == "1")

        def _load():
            meta = read_generation(pinned) if pinned else active()
            if pinned and meta.get("validated"):
                meta = dict(meta, metadata_only=False)
            return search_versions.attach(meta, pinned_build, allow_sealed=allow_sealed)

        use_cache = active is _config_mod.active and read_generation is _config_mod.read_generation
        ttl = 0.0
        if use_cache:
            try:
                ttl = float(current_config().get("manifest_cache_ttl", 2.0))
            except RuntimeError:
                ttl = 0.0
        if ttl > 0:
            root = _config_mod.ROOT
            active_sig = None if pinned else _stat_sig(root / "var/active.json")
            gen_name = pinned
            if not gen_name and active_sig is not None:
                cached_active = hot_cache.get_manifest(
                    ("active_pointer", str(root), active_sig),
                    ttl,
                    lambda: json.loads((root / "var/active.json").read_text())["generation"],
                )
                gen_name = cached_active
            search_sig = (
                _stat_sig(root / "var/generations" / gen_name / "search-active.json")
                if (gen_name and not pinned_build)
                else None
            )
            return hot_cache.get_manifest(
                ("generation", str(root), pinned, pinned_build, allow_sealed, active_sig, search_sig),
                ttl,
                _load,
            )
        return _load()
    except RuntimeError as e:
        raise HTTPException(503, str(e))


def entity_ok(entity):
    if entity not in ENTITIES:
        raise HTTPException(404, "unknown entity")


def require_search(meta, entity=None):
    if (meta.get("_search_error") or meta.get("_search_disabled") or (meta.get("metadata_only") and not meta.get("_search_build"))
            or (entity and (meta.get("_search_build") or {}).get("incremental") and entity not in meta["_search_build"]["indexes"])):
        raise HTTPException(503, detail={
            "code": "search_not_ready", "generation": meta["generation"],
            "message": "Full metadata is available; text search has not passed validation.",
        })


def availability(meta):
    from .manage import health

    manifest = meta.get("_search_build") or {}
    engine = manifest.get("engine", "opensearch") if manifest else config().get("search_engine", "opensearch")
    backends = {name: health(name) for name in ("clickhouse", engine)}
    if manifest.get("engine") == "manticore" and backends["manticore"]:
        from .manticore_api import client
        from .manticore_build import tables
        try:
            backends["manticore"] = {s["index"] for s in manifest["segments"]} <= tables(client())
        except (BackendError, httpx.HTTPError, ValueError):
            backends["manticore"] = False
    if manifest.get("incremental") and manifest.get("views"):
        try:
            state = backend().os("GET","/_cluster/health/"+",".join(manifest["views"].values()))
            backends["opensearch"] = state.get("status") in ("green","yellow")
        except (BackendError,httpx.HTTPError,ValueError):
            backends["opensearch"] = False
    metadata = bool(meta.get("validated") or meta.get("metadata_only"))
    return dict(
        metadata_ready=metadata and backends["clickhouse"],
        metadata_complete=metadata and meta.get("mode") == "full" and meta.get("snapshot_complete", True),
        search_ready=not meta.get("_search_error") and not meta.get("_search_disabled")
        and bool(meta.get("_search_build") or (meta.get("validated") and not meta.get("metadata_only", False)))
        and all(backends.values()),
        backends=backends,
    )


def search_coverage(meta):
    manifest = meta.get("_search_build") or {}
    from .search_scopes import catalog_path
    catalog = {}
    path = catalog_path(meta["generation"]) if meta.get("generation") else None
    if path and path.exists():
        try:
            value = json.loads(path.read_text())
            catalog = {k:value.get(k) for k in ("state","phase","rule_version","count","finalized_count","owners","rule_counts","author_seeds","evidence_counts","baseline","repair_checked","repair_written","repair_after","repair_end","repaired_from","updated","error")}
        except (OSError, ValueError):
            pass
    extra = {}
    if manifest.get("engine") == "manticore":
        from .manticore_api import coverage
        extra = coverage(manifest)
    return dict(default_scope="available", published_scopes=manifest.get("ready_scopes", []),
                global_search_complete=bool(manifest.get("global_complete", not manifest.get("incremental") and bool(manifest))),
                entities={e:dict(ready=e in manifest.get("indexes", {}), indexed_entities=manifest.get("entities", {}).get(e, {}).get("count",0)) for e in ENTITIES},
                catalog=catalog,
                **extra)


def params_only(request, allowed):
    if unknown := set(request.query_params) - set(allowed):
        raise HTTPException(
            422, "unsupported parameters: " + ", ".join(sorted(unknown))
        )
    if len(request.query_params) != len(request.query_params.multi_items()):
        raise HTTPException(422, "duplicate query parameters are not supported")


VIRTUAL_WORK_FIELDS = frozenset({"version_group_summary", "citation_counts_summary", "doi_conflict", "preprint_warning", "lithub_enrichment"})


def requested_virtual_fields(select):
    if not select:
        return set()
    return {name for name in select.split(",") if name in VIRTUAL_WORK_FIELDS}


def effective_work_select(select, include_lithub=False):
    if not include_lithub or not select:
        return select
    names = select.split(",")
    return select if "lithub_enrichment" in names else select + ",lithub_enrichment"


def enrich_works(b, docs, select, include_lithub=False):
    want = requested_virtual_fields(select)
    if include_lithub:
        want = set(want) | {"lithub_enrichment"}
    if not want or not docs:
        return docs
    from . import version_metrics

    need_summary = "version_group_summary" in want or "citation_counts_summary" in want
    summary_map = version_metrics.summaries(b, list(docs)) if need_summary else {}
    cite_map = (
        version_metrics.citation_counts_summaries(b, docs, summary_map=summary_map)
        if "citation_counts_summary" in want
        else {}
    )
    lithub_map = (
        overlay_store.fetch_lithub_enrichments(b, docs)
        if "lithub_enrichment" in want
        else {}
    )
    out = {}
    for key, rec in docs.items():
        extra = {}
        if "doi_conflict" in want or "preprint_warning" in want:
            diag = version_metrics.work_diagnostics(rec)
            if "doi_conflict" in want:
                extra["doi_conflict"] = diag["doi_conflict"]
            if "preprint_warning" in want:
                extra["preprint_warning"] = diag["preprint_warning"]
        if "version_group_summary" in want:
            extra["version_group_summary"] = summary_map.get(key)
        if "citation_counts_summary" in want:
            extra["citation_counts_summary"] = cite_map.get(key)
        if "lithub_enrichment" in want:
            extra["lithub_enrichment"] = lithub_map.get(key)
        out[key] = dict(rec, **extra) if extra else rec
    return out


def title_equal_filter(base_query, title_equal, has_search=False):
    import re

    exact = normalize_title(title_equal)
    must = [base_query]
    if not has_search and exact:
        tokens = re.findall(r"[0-9a-zA-Z]{2,}|[\u4e00-\u9fff]+", exact)
        if not tokens:
            tokens = re.findall(r"[0-9a-zA-Z\u4e00-\u9fff]+", exact)
        if tokens:
            must.append(
                {
                    "multi_match": {
                        "query": " ".join(tokens[:24]),
                        "fields": ["name"],
                        "type": "best_fields",
                        "operator": "and",
                    }
                }
            )
    return {
        "bool": {
            "must": must,
            "filter": [{"term": {"name_exact": exact}}],
        }
    }


def selected(record, fields):
    if not fields:
        return record
    names = fields.split(",")
    if any(not f or "." in f for f in names):
        raise ValueError("select supports comma-separated top-level source fields")
    # Snapshot entities evolve; missing requested fields stay null, never invented.
    return {f: record.get(f) for f in names}


limiter = {}
inflight = 0


@app.middleware("http")
async def controls(request: Request, call_next):
    global inflight
    if request.url.path == "/" or request.url.path.startswith("/assets/"):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response
    if request.url.path in [
        "/healthz", "/readyz",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/docs/oauth2-redirect",
    ]:
        return await call_next(request)
    c = current_config()
    is_overlay_write = request.url.path.startswith("/v1/overlay/") and request.url.path != "/v1/overlay/status"
    supplied = request.headers.get("x-api-key", "")
    if not supplied and request.headers.get("authorization", "").lower().startswith("bearer "):
        supplied = request.headers["authorization"][7:]
    if not supplied:
        supplied = request.query_params.get("api_key", "")
    if not is_overlay_write and c.get("auth_required", True) and not any(hmac.compare_digest(supplied.encode(), k.encode()) for k in c["api_keys"]):
        observability.record(request.method, request.url.path, 401, 0.0, slow_threshold=0.0)
        return JSONResponse({"detail": "valid X-API-Key required"}, 401)
    if is_overlay_write or not c.get("auth_required", True):
        supplied = ""
    if c["qps"] > 0:
        now = time.monotonic()
        tokens, last = limiter.get(supplied, (c["burst"], now))
        tokens = min(c["burst"], tokens + (now - last) * c["qps"])
        if tokens < 1:
            observability.record(request.method, request.url.path, 429, 0.0, slow_threshold=0.0)
            return JSONResponse(
                {"detail": "rate limit exceeded"}, 429, headers={"Retry-After": "1"}
            )
        limiter[supplied] = (tokens - 1, now)
    if c["concurrency"] > 0 and inflight >= c["concurrency"]:
        observability.record(request.method, request.url.path, 429, 0.0, slow_threshold=0.0)
        return JSONResponse(
            {"detail": "concurrency limit exceeded"}, 429, headers={"Retry-After": "1"}
        )
    per_worker_limit = int(c.get("per_worker_concurrency", 0))
    if per_worker_limit > 0 and inflight >= per_worker_limit:
        observability.record_overload()
        return JSONResponse(
            {"detail": "per-worker concurrency limit exceeded"}, 429, headers={"Retry-After": "1"}
        )
    inflight += 1
    started = time.monotonic()
    slow_threshold = float(c.get("slow_query_seconds", 2.0))
    deadline_token = DEADLINE.set(started + c["query_timeout"])
    search_token = search_versions.CONTEXT.set(None)
    try:
        # Count uploads against both concurrency and total request duration.
        if request.method == "POST":

            async def read_body():
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > 1024 * 1024:
                        return None
                return bytes(body)

            body = await asyncio.wait_for(read_body(), timeout=c["query_timeout"])
            if body is None:
                observability.record(request.method, request.url.path, 413, time.monotonic() - started, slow_threshold=slow_threshold)
                return JSONResponse({"detail": "request body exceeds 1 MiB"}, 413)
            request._body = body
        remaining = max(0.001, started + c["query_timeout"] - time.monotonic())
        response = await asyncio.wait_for(call_next(request), timeout=remaining)
        elapsed = time.monotonic() - started
        if request.url.path.startswith("/v1/overlay/"):
            data_source_hdr = "local-openalex-overlay"
        elif request.url.path.startswith("/v1/arxiv/"):
            data_source_hdr = (
                "local-arxiv-source+overlay"
                if (overlay_store.overlay_ready() and request.query_params.get("include_overlay", "true").lower() not in ("false", "0"))
                else "local-arxiv-source"
            )
        elif (
            overlay_store.overlay_ready()
            and request.query_params.get("include_overlay", "true").lower() not in ("false", "0")
            and request.query_params.get("search_scope") != "metadata"
        ):
            data_source_hdr = "local-openalex-snapshot+overlay"
        else:
            data_source_hdr = "local-openalex-snapshot"
        response.headers["X-Data-Source"] = data_source_hdr
        observability.record(request.method, request.url.path, response.status_code, elapsed, slow_threshold=slow_threshold)
        if slow_threshold > 0 and elapsed >= slow_threshold:
            LOG.warning(
                "SLOW_REQUEST %s %s %s %.3fs",
                request.method,
                request.url.path,
                response.status_code,
                elapsed,
            )
        LOG.info(
            "%s %s %s %.3fs",
            request.method,
            request.url.path,
            response.status_code,
            elapsed,
        )
        return response
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - started
        observability.record(request.method, request.url.path, 504, elapsed, slow_threshold=slow_threshold)
        LOG.warning("SLOW_REQUEST %s %s 504 %.3fs", request.method, request.url.path, elapsed)
        return JSONResponse({"detail": "request deadline exceeded"}, 504)
    finally:
        DEADLINE.reset(deadline_token)
        search_versions.CONTEXT.reset(search_token)
        inflight -= 1


@app.exception_handler(ValueError)
async def bad_request(request, ex):
    return JSONResponse({"detail": str(ex)}, 422)


@app.exception_handler(TimeoutError)
async def deadline_error(request, ex):
    return JSONResponse({"detail": "request deadline exceeded"}, 504)


@app.exception_handler(BackendError)
async def backend_error(request, ex):
    LOG.error("Backend request failed: %s", ex)
    return JSONResponse(
        {"detail": "backend unavailable, timed out, or returned incomplete results"},
        503,
    )


@app.exception_handler(httpx.HTTPError)
async def http_error(request, ex):
    return JSONResponse({"detail": "backend connection or query timeout"}, 503)


@app.get("/healthz")
def healthz():
    return {"status": "alive"}


@app.get("/readyz")
def readyz():
    try:
        meta = generation()
        available = availability(meta)
        metadata_only = (meta.get("metadata_only") and not meta.get("_search_build")
                         and not meta.get("_search_error") and not meta.get("_search_disabled"))
        ready = bool(available["metadata_ready"] and (available["search_ready"] or metadata_only))
        return JSONResponse({"ready": ready, "generation": meta["generation"],
                             "search_build": (meta.get("_search_build") or {}).get("build"),
                             **available}, status_code=200 if ready else 503)
    except (HTTPException, RuntimeError, OSError, ValueError):
        return JSONResponse({"ready": False}, status_code=503)


@app.get("/metrics")
def metrics(request: Request, format: Literal["prometheus", "json"] = "prometheus"):
    params_only(request, ["format"])
    if format == "json":
        return observability.snapshot_json(inflight=inflight)
    return PlainTextResponse(
        observability.render_prometheus(inflight=inflight),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/status")
def status(request: Request):
    params_only(request, [])
    meta = generation()
    g = meta["generation"]
    validation = ROOT / "var/generations" / g / (
        "metadata-release.json" if meta.get("metadata_only") else "validation.json"
    )
    notes = Path(meta["snapshot"]) / "RELEASE_NOTES.txt" if meta.get("snapshot") else None
    release = re.search(r"^RELEASE (\d{4}-\d{2}-\d{2})", notes.read_text(), re.M) if notes and notes.exists() else None
    coverage = json.loads(validation.read_text())["entities"] if validation.exists() else {}
    if meta.get("_search_build"):
        coverage = {e: dict(v, indexed_entities=meta["_search_build"]["entities"].get(e, {}).get("count", 0)) for e, v in coverage.items()}

    pipeline = {}
    from .earth_control import read_json
    from .config import generation_path
    try:
        candidate = read_json(generation_path(g) / "manticore-candidate.json")
        path = search_versions.build_path(g, candidate["build"])
        state = read_json(path / "build.json")
        pipeline = {k: state.get(k) for k in ("build", "engine", "state", "entities", "updated", "error", "expected_groups",
                    "physical_layout", "rebuild_source", "source_reconciliation")}
        pipeline["sealed_segments"] = [dict(index=s["index"], count=s["count"],
            disk_chunks=s.get("index_check", {}).get("disk_chunks"), restore_verified=s.get("restore_verified"))
            for s in state["segments"] if s.get("sealed")]
        for name in ("publication", "pause"):
            if (path / (name + ".json")).exists():
                pipeline[name] = read_json(path / (name + ".json"))
        observation = path / "observation.json"
        if observation.exists():
            pipeline["observation"] = read_json(observation)
        if (path / "progress.json").exists():
            pipeline["progress"] = read_json(path / "progress.json")
        if state.get("parent"):
            parent_path = search_versions.build_path(g, state["parent"])
            pipeline["parent"] = dict(build=state["parent"], observation=read_json(parent_path / "observation.json"))
            for name in ("mixed-load", "mixed-recovery", "serving-retest"):
                report = parent_path / "qualification" / (name + ".json")
                if report.exists():
                    value = read_json(report)
                    pipeline["parent"][name] = {k: value.get(k) for k in
                        ("state", "passed", "error", "requests", "errors", "p95_seconds", "p99_seconds", "build_records_added")}
    except FileNotFoundError:
        legacy = generation_path(g) / "search-pipeline.json"
        if legacy.exists():
            pipeline = read_json(legacy)
    drift = {}
    alerts = None
    try:
        from . import manage

        drift = manage.version_drift()
        alert_path = ROOT / "var/run/resource-alerts.json"
        if alert_path.exists():
            alerts = json.loads(alert_path.read_text())
    except Exception:
        pass
    return {
        "version_groups": __import__("openalex_api.versions_reader", fromlist=["status"]).status(),
        "arxiv": __import__("openalex_api.arxiv_pipeline", fromlist=["status"]).status(),
        "overlay": overlay_store.overlay_status(),
        "ui": _config_mod.ui_config(current_config()),
        "application_version": __import__("openalex_api").__version__,
        "auth_required": current_config().get("auth_required", True),
        "author_works_index_ready": bool(g and __import__("openalex_api.author_works_index", fromlist=["is_ready"]).is_ready(None, g)),
        "version_drift": drift,
        "resource_alerts": alerts,
        "search_pipeline": pipeline,
        "generation": g,
        "search_build": (meta.get("_search_build") or {}).get("build"),
        "search_error": meta.get("_search_error") or ((pipeline.get("error") or (pipeline.get("observation") or {}).get("error")) if not meta.get("_search_build") else None),
        "search_coverage": search_coverage(meta),
        "complete": meta.get("complete", False),
        "mode": meta["mode"],
        "snapshot_manifest_sha256": meta["manifest_sha256"],
        "snapshot_date": release.group(1) if release else None,
        "coverage": coverage,
        **availability(meta),
        "source": "local OpenAlex snapshot",
        "upstream_sync": False,
    }


@app.get("/capabilities")
def capabilities(request: Request):
    params_only(request, [])
    try:
        meta = generation()
    except HTTPException:
        meta = {}
    from . import official
    from .official_text import PROJECTED
    from .exports import status as export_capabilities
    return {
        "version_groups": __import__("openalex_api.versions_reader", fromlist=["status"]).status(),
        "arxiv": __import__("openalex_api.arxiv_pipeline", fromlist=["status"]).status(),
        "overlay": overlay_store.overlay_status(),
        "exports": export_capabilities(),
        "query_combinations": {"works": ["text+author_name+year", "text+author_id+institution_id", "text+source+topic+oa+type+language"], "local_authorship": "same authorship", "official_authorship": "work-level intersection"},
        "generation": meta.get("generation"),
        **availability(meta),
        "search_coverage": search_coverage(meta),
        "entities": ENTITIES,
        "small_directories": __import__("openalex_api.directories", fromlist=["capabilities"]).capabilities(),
        "filters": FIELDS,
        "search_fields": SEARCH_FIELDS,
        "author_search": "works only; publication-time author name combined with title/abstract and filters; author identity is not inferred",
        "sort": SORTS,
        "group_by": GROUPS,
        "pagination": {
            "default": 25,
            "max": 100,
            "page_window": 10000,
            "cursor_ttl_seconds": config()["cursor_ttl"],
            "cursor_bound_to_query_and_generation": True,
        },
        "filter_syntax": "AND: comma; same-field OR: |; NOT: !; numeric/date range: low..high, >=value, <value; missing: null; present: !null",
        "authorship_semantics": "positive author/institution/orcid/ror predicates must match the same authorship; negative predicates exclude a work with any matching authorship",
        "corpus": "core means is_xpac=false in this local snapshot; null is not core",
        "match": "Unique exact DOI may be accepted. Bibliographic candidates are uncalibrated ranking scores, not probabilities; never auto-accepted.",
        "group_counts": "terms buckets include error bounds and omitted document count; country/topic buckets can overlap",
        "unsupported": [
            "upstream synchronization",
            "Crossref envelope emulation",
            "semantic search",
            "PDF/full text retrieval",
            "multi-hop graph search",
            "graph+text combined filtering",
            "calibrated fuzzy match acceptance",
            "spelling correction",
        ],
        "title_equal": "normalized complete name/title equality with automatic lexical prefilter, safely accepts punctuation, up to 8191 characters",
        "batch_endpoints": {
            "works": "POST /v1/works/batch (1..100 OpenAlex IDs, OVL IDs, DOIs or arXiv IDs; select supports version_group_summary, citation_counts_summary, doi_conflict, preprint_warning, lithub_enrichment)",
            "authors": "POST /v1/authors/batch (1..100 OpenAlex Author IDs or ORCIDs; returns HTTP 200 with per-item status)",
        },
        "author_filters": {
            "institution": "alias for current_institution (last_known_institutions ID) on /v1/authors",
            "country": "mapped via published institutions catalog country_code on /v1/authors",
            "affiliation_search": "resolves institution names/aliases via institutions catalog on /v1/authors",
        },
        "work_virtual_select_fields": sorted(VIRTUAL_WORK_FIELDS),
        "version_folding": {
            "routes": ["/v1/works", "/works"],
            "parameter": "fold_versions=true (optional, default false; exact global folding for author queries and bounded-window folding/reranking for text queries)",
            "group_sorts": [
                "group_cited_by_groups:desc",
                "group_cited_by_groups:asc",
                "group_cited_by_count:desc",
                "group_cited_by_count:asc",
                "dedup_cited_by_groups:desc",
                "dedup_cited_by_groups:asc",
            ],
            "group_citation_routes": ["/v1/works/{id}/citations?scope=group", "/v1/works/{id}/references?scope=group", "/v1/works/{id}/citation-counts?scope=group", "/v1/works/{id}/citation-network?scope=group"],
        },
        "citation_network": {
            "route": "GET /v1/works/{work_id}/citation-network",
            "parameters": ["scope=record|group", "max_references=1..60", "max_citations=1..60", "sort=impact|recent", "include_overlay=true|false", "include_lithub=true|false"],
            "description": "Bounded read-only local citation lineage subgraph returning focal work, ranked outgoing references, ranked incoming citations, and internal cross-citation edges",
        },
        "overlay_modes": {
            "merged": "include_overlay=true (default)",
            "baseline_only": "include_overlay=false",
            "overlay_only": "overlay_only=true on /v1/works and /works",
        },
        "observability": {
            "metrics_route": "/metrics",
            "formats": ["prometheus", "json"],
            "slow_query_seconds": float(current_config().get("slow_query_seconds", 2.0)),
        },
        "concurrency_and_caching": {
            "per_worker_concurrency": int(current_config().get("per_worker_concurrency", 0)),
            "hot_cache_entries": int(current_config().get("hot_cache_entries", 2000)),
            "hot_cache_meta_entries": int(current_config().get("hot_cache_meta_entries", 8000)),
            "manticore_broad_threads": int(current_config().get("manticore_broad_threads", 32)),
        },
        "author_works_index_ready": bool(meta.get("generation") and __import__("openalex_api.author_works_index", fromlist=["is_ready"]).is_ready(None, meta["generation"])),
        "counts": "bounded counts default to exact up to 10000 then gte; count=exact requests exact computation",
        "source_records": "all original JSON fields are retained; select returns top-level fields, missing selected fields as null",
        "search_engine": (meta.get("_search_build") or {}).get("engine", config().get("search_engine", "opensearch")),
        "manticore_limitations": ["no fuzzy/proximity operators", "no text aggregations or date range sorting", "only published immutable collections", "counts apply to indexed coverage"],
        "official_compatibility": {
            "complete": False,
            "reference": "https://help.openalex.org/api/",
            "paths": "/{entity} and /{entity}/{identifier}",
            "filters": {e: official.fields(e) for e in ENTITIES},
            "graph_filters": ["cites", "cited_by", "related_to"],
            "has_filters": {e: official.has_fields(e) for e in ENTITIES},
            "metadata_execution": "Works lists default to published indexes when available; exact identifier-only filters retain imported coverage. Use search_scope=metadata explicitly for source predicates. Metadata scans can exceed the deadline.",
            "works_default_scope": "available when an index is published; metadata otherwise",
            "metadata_scope": "search_scope=metadata on /works and official query exports; no text search",
            "indexed_filters": {e: sorted(k for k in PROJECTED if k in official.fields(e)) for e in ENTITIES},
            "default_sort": "id:asc (local stable order)",
            "auth_required": config().get("auth_required", True),
            "auth": ["X-API-Key", "Authorization: Bearer", "api_key query parameter (local key)"] if config().get("auth_required", True) else [],
            "pending": ([] if (meta.get("_search_build") or {}).get("global_complete") else ["remaining subject/entity text index qualification"]) + ["upstream fulltext search",
                "metric group sorts and numeric range buckets", "text search combined with every metadata filter",
                "semantic search and reranking", "merged ID maps and observed ORCID lookup",
                "post-snapshot entities, OQL/OQO, autocomplete, text tagging, upstream synchronization"],
        },
    }


@app.get("/v1/arxiv/works")
def arxiv_listing(request: Request, per_page: int = Query(25,ge=1,le=100), cursor: str | None = None):
    from . import arxiv_api, arxiv_index
    from .manticore_api import client
    params_only(request, arxiv_index.PARAMS | {'per_page','cursor'})
    return arxiv_api.listing(backend(),client(),{k:v for k,v in request.query_params.items() if k in arxiv_index.PARAMS},per_page,cursor)


@app.get("/v1/arxiv/lookup")
def arxiv_lookup(request: Request, identifier: str, include_overlay: bool = True):
    from . import arxiv_api
    params_only(request, {'identifier', 'include_overlay'})
    return arxiv_api.lookup(backend(), identifier, include_overlay=include_overlay)


@app.get("/v1/works/{work_id}/version-group")
def work_version_group(work_id: str, request: Request):
    from . import versions_api
    params_only(request, [])
    return versions_api.work(backend(),work_id)


@app.get("/v1/works/{work_id}/version-candidates")
def version_candidates(work_id: str, request: Request, relationship_release: str | None = None,
                       cursor: str | None = None, per_page: int = Query(25,ge=1,le=100)):
    from . import versions_api
    params_only(request, {'relationship_release','cursor','per_page'})
    return versions_api.candidates(backend(),work_id,relationship_release,cursor,per_page)


@app.get("/v1/version-groups/{group_id}")
def version_group(group_id: str, request: Request):
    from . import versions_api
    params_only(request, [])
    return versions_api.group(backend(),group_id)


@app.get("/v1/works/{work_id}/versions")
def work_versions(work_id: str, request: Request):
    from . import arxiv_api
    params_only(request, [])
    return arxiv_api.versions(backend(),work_id)


# Specific task routes must precede the generic entity listing/detail routes.
app.include_router(overlay_api.router)


@app.post("/v1/exports", status_code=202)
def export_create(payload: dict):
    from .exports import create
    return create(payload, generation())


@app.get("/v1/exports")
def export_list(request: Request, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    from .exports import listing
    params_only(request, ['offset', 'limit'])
    return listing(offset, limit)


@app.get("/v1/exports/{job}")
def export_status(job: str):
    from .exports import get
    try:
        return get(job)
    except FileNotFoundError:
        raise HTTPException(404, 'export not found')


@app.post("/v1/exports/{job}/{action}")
def export_control(job: str, action: Literal['cancel', 'resume']):
    from .exports import control
    try:
        return control(job, action)
    except FileNotFoundError:
        raise HTTPException(404, 'export not found')


@app.get("/v1/exports/{job}/files/{name}")
def export_download(job: str, name: str):
    from .exports import download
    try:
        return FileResponse(download(job, name), filename=name, media_type='application/octet-stream')
    except FileNotFoundError:
        raise HTTPException(404, 'export file not found')


@app.get("/v1/{entity}")
def listing(
    entity: str,
    request: Request,
    search: str = Query("", max_length=2000),
    search_field: str = "all",
    search_scope: str = "available",
    filter: str = Query("", max_length=8000),
    corpus: str = "all",
    sort: str | None = None,
    select: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1, le=100),
    cursor: str | None = None,
    group_by: str | None = None,
    count: Literal["exact", "bounded"] = "bounded",
    title_equal: str | None = Query(None, max_length=8191),
    author_search: str = Query("", max_length=500),
    affiliation_search: str = Query("", max_length=500),
    fold_versions: bool = False,
    include_overlay: bool = True,
    overlay_only: bool = False,
    include_lithub: bool = False,
):
    params_only(
        request,
        [
            "search",
            "search_field",
            "search_scope",
            "filter",
            "corpus",
            "sort",
            "select",
            "page",
            "per_page",
            "cursor",
            "group_by",
            "count",
            "title_equal",
            "author_search",
            "affiliation_search",
            "fold_versions",
            "include_overlay",
            "overlay_only",
            "include_lithub",
        ],
    )
    entity_ok(entity)
    if fold_versions and entity != "works":
        raise ValueError("fold_versions applies only to works")
    if overlay_only and entity != "works":
        raise ValueError("overlay_only applies only to works")
    if overlay_only and not include_overlay:
        raise ValueError("overlay_only cannot be combined with include_overlay=false")
    if include_lithub and entity != "works":
        raise ValueError("include_lithub applies only to works")
    eff_select = effective_work_select(select, include_lithub) if entity == "works" else select
    if (
        entity == "works"
        and overlay_only
        and not search
        and not author_search
        and title_equal is None
        and not filter
        and not group_by
        and not cursor
    ):
        meta_cur = generation()
        b = backend()
        total, items = overlay_store.list_recent_overlay_works(
            b, per_page=per_page, page=page, sort=sort
        )
        page_ids = [wid for wid, _ in items]
        by_key = {wid: rec for wid, rec in items}
        if by_key and (bool(requested_virtual_fields(eff_select)) or include_lithub):
            by_key = enrich_works(b, by_key, eff_select, include_lithub=include_lithub)
        records = [selected(by_key[wid], eff_select) for wid in page_ids if wid in by_key]
        ovl_st = overlay_store.overlay_state()
        return {
            "meta": {
                "generation": meta_cur["generation"],
                "search_scope": "overlay",
                "query_backend": "overlay",
                "count": total,
                "count_relation": "eq",
                "per_page": per_page,
                "page": page,
                "next_cursor": None,
                "overlay": {
                    "included": True,
                    "overlay_only": True,
                    "generation": ovl_st.get("overlay_generation"),
                    "works_count": int(ovl_st.get("works_count") or 0),
                    "overlay_hit_ids": page_ids,
                },
            },
            "results": records,
            "group_by": None,
        }
    from .directories import ENTITIES as SMALL_DIRECTORIES
    if entity in SMALL_DIRECTORIES:
        if search_field not in ("all", "title") or search_scope != "available" or corpus != "all" or author_search or affiliation_search or title_equal is not None:
            raise ValueError("small directories support name search and source metadata filters")
        params = dict(search=search, filter=filter, per_page=per_page)
        for name, value in (("select", select), ("sort", sort), ("group_by", group_by), ("cursor", cursor)):
            if value is not None:
                params[name] = value
        if cursor is None:
            params["page"] = page
        return official.execute(backend(), generation(), entity, params)
    affil_ids = None
    effective_filter = filter
    if entity == "authors" and filter:
        # OpenAlex authors store country_code on last_known_institutions rather than top-level country_code.
        kept_parts = []
        country_filters = []
        for item in filter.split(","):
            if item.startswith("country:") and not item.startswith("country:!") and item != "country:null":
                country_filters.append(item)
            else:
                kept_parts.append(item)
        if country_filters:
            effective_filter = ",".join(kept_parts)
            inst_body = query("institutions", search=affiliation_search or "", filters=",".join(country_filters))
            from .catalogs import include_aliases
            include_aliases(inst_body["query"])
            inst_res = search_listing("institutions", inst_body, "id", 1, 100, None, "bounded", search_scope="available")
            affil_ids = [canonical_id(r.get("id")) for r in inst_res.get("results") or [] if canonical_id(r.get("id"))]
            affiliation_search = ""
    if affiliation_search:
        if entity != "authors":
            raise ValueError("affiliation_search applies only to authors")
        inst_body = query("institutions", search=affiliation_search)
        from .catalogs import include_aliases
        include_aliases(inst_body["query"])
        inst_res = search_listing("institutions", inst_body, "id", 1, 100, None, "bounded", search_scope="available")
        affil_ids = [canonical_id(r.get("id")) for r in inst_res.get("results") or [] if canonical_id(r.get("id"))]
    from . import author_works_index
    is_group_sort = entity == "works" and sort in author_works_index.GROUP_SORTS
    if entity == "works" and not overlay_only and (fold_versions or is_group_sort) and not search and not author_search and title_equal is None and corpus == "all" and not group_by and not cursor and effective_filter:
        # Exact global folding & group-citation sorting for pure author/ORCID filters.
        parts = [item.split(":", 1) for item in effective_filter.split(",") if ":" in item]
        mapped = []
        pure_author = bool(parts)
        for k, v in parts:
            if k == "author":
                mapped.append(("authorships.author.id", v))
            elif k == "orcid":
                mapped.append(("authorships.author.orcid", v))
            else:
                pure_author = False
                break
        if pure_author:
            meta_cur = generation()
            g_cur = meta_cur["generation"]
            b = backend()
            if author_works_index.is_ready(b, g_cur) and author_works_index.can_fast_execute(mapped, sort, None, None, None):
                total, page_ids, collapsed = author_works_index.fast_page(b, g_cur, mapped, sort, page, per_page, fold_versions=fold_versions)
                docs = b.details(g_cur, "works", page_ids) if page_ids else {}
                docs = enrich_works(b, docs, eff_select, include_lithub=include_lithub)
                records = [selected(docs[k], eff_select) for k in page_ids if k in docs]
                return {
                    "meta": {
                        "generation": g_cur,
                        "search_scope": search_scope,
                        "query_backend": "author_works_index",
                        "count": total,
                        "count_relation": "eq",
                        "per_page": per_page,
                        "page": page,
                        "next_cursor": None,
                        "folded_versions": fold_versions,
                        "collapsed_duplicates": collapsed,
                    },
                    "results": records,
                    "group_by": None,
                }
    effective_sort = "cited_by_count:desc" if is_group_sort else sort
    body = query(entity, search, search_field, effective_filter, corpus, effective_sort, group_by, author_search, affiliation_institution_ids=affil_ids)
    if title_equal is not None:
        body["query"] = title_equal_filter(body["query"], title_equal, has_search=bool(search))
    if entity in ("authors", "institutions"):
        from .catalogs import include_aliases
        include_aliases(body["query"])
    want_virtual = entity == "works" and (bool(requested_virtual_fields(eff_select)) or include_lithub)
    if not fold_versions and not want_virtual and not is_group_sort:
        return search_listing(entity, body, eff_select, page, per_page, cursor, count, search_scope=search_scope, include_overlay=include_overlay, overlay_only=overlay_only)
    fetch_per_page = min(100, max(per_page * 3, 100)) if (is_group_sort and page == 1 and not cursor) else per_page
    result = search_listing(entity, body, None, page, fetch_per_page, cursor, count, search_scope=search_scope, include_overlay=include_overlay, overlay_only=overlay_only)
    b = backend()
    records = result["results"]
    if fold_versions:
        from . import version_metrics
        records, collapsed = version_metrics.fold_work_results(b, result["meta"]["generation"], records)
        result["meta"]["folded_versions"] = True
        result["meta"]["collapsed_duplicates"] = collapsed
    if is_group_sort:
        from . import version_metrics
        by_key = {canonical_id(r.get("id")): r for r in records if canonical_id(r.get("id"))}
        c_map = version_metrics.citation_counts_summaries(b, by_key)
        sort_field, _, sort_dir = sort.partition(":")
        metric_key = "group_cited_by_count" if sort_field == "group_cited_by_count" else "dedup_cited_by_groups"
        records.sort(
            key=lambda r: (int((c_map.get(canonical_id(r.get("id"))) or {}).get(metric_key) or r.get("cited_by_count") or 0), canonical_id(r.get("id")) or ""),
            reverse=(sort_dir != "asc"),
        )
        records = records[:per_page]
    if want_virtual:
        by_key = {canonical_id(r.get("id")): r for r in records if canonical_id(r.get("id"))}
        enriched = enrich_works(b, by_key, eff_select, include_lithub=include_lithub)
        records = [enriched.get(canonical_id(r.get("id")), r) for r in records]
    result["results"] = [selected(r, eff_select) for r in records]
    result["meta"]["per_page"] = per_page
    return result


def search_listing(entity, body, select, page, per_page, cursor, count="exact", scores=False, search_scope="available", include_overlay=True, overlay_only=False):
    from .search_scopes import validate_scope
    validate_scope(search_scope)
    meta = generation()
    route = meta.get("_search_build") or {}
    if cursor and cursor != "*":
        token = decode_cursor(cursor, config()["cursor_secret"])
        if token.get("kind") == "manticore":
            route = dict(engine="manticore")
    if route.get("engine") == "manticore":
        from .manticore_api import listing as manticore_listing
        return manticore_listing(entity, body, select, page, per_page, cursor, count, scores, search_scope, meta, include_overlay=include_overlay, overlay_only=overlay_only)
    c = config()
    b = backend()
    body["track_total_hits"] = True if count == "exact" else 10000
    fp = fingerprint(dict(entity=entity, body=body, select=select, per_page=per_page, search_scope=search_scope))
    payload = None
    if cursor and cursor != "*":
        if page != 1:
            raise ValueError("cursor and page cannot be combined")
        payload = decode_cursor(cursor, c["cursor_secret"])
        if payload["query"] != fp:
            raise ValueError("cursor belongs to a different query")
        meta = read_generation(payload["generation"])
        if payload.get("search_build"):
            import os
            meta = search_versions.attach(meta, payload["search_build"], allow_sealed=bool(
                os.environ.get("OPENALEX_GENERATION") == payload["generation"] and os.environ.get("OPENALEX_SEARCH_VALIDATION") == "1"))
        else:
            search_versions.CONTEXT.set((meta["generation"], None))
        require_search(meta, entity)
        pit = payload["pit"]
        body["search_after"] = payload["after"]
    else:
        if page * per_page > 10000:
            raise ValueError("use cursor beyond the first 10,000 results")
        meta = generation()
        require_search(meta, entity)
        from .search_scopes import scope_info
        scope = scope_info(meta, entity, search_scope)
        pit = b.os(
            "POST",
            "/"
            + (scope["indexes"] or index(meta["generation"], entity))
            + f"/_search/point_in_time?keep_alive={c['cursor_ttl']}s",
        )["pit_id"]
        body["from"] = (page - 1) * per_page
    from .search_scopes import scope_info
    scope = scope_info(meta, entity, search_scope)
    if scope.get("scope_filter"):
        body["query"] = {"bool": {"must": [body["query"]], "filter": [scope["scope_filter"]]}}
    g = meta["generation"]
    body.update(
        size=per_page + 1,
        pit={"id": pit, "keep_alive": str(c["cursor_ttl"]) + "s"},
        timeout=str(c["query_timeout"]) + "s",
    )
    if body.get("from", 0) + body["size"] > 10000:
        body["size"] = per_page
    result = b.os("POST", "/_search", body)
    hits = result["hits"]["hits"]
    total = result["hits"]["total"]
    if count == "exact" and total["relation"] != "eq":
        raise BackendError("backend did not return an exact total")
    more = len(hits) > per_page or (
        len(hits) == per_page
        and (
            total["relation"] == "gte"
            or body.get("from", 0) + len(hits) < total["value"]
        )
    )
    if payload:
        more = len(hits) > per_page
    hits = hits[:per_page]
    keys = [h["_id"] for h in hits]
    details = b.details(g, entity, keys)
    if len(details) != len(keys):
        raise BackendError("search/details generation inconsistency")
    next_cursor = None
    if more and hits:
        next_cursor = encode_cursor(
            dict(
                generation=g,
                query=fp,
                search_build=(meta.get("_search_build") or {}).get("build"),
                pit=result.get("pit_id", pit),
                after=hits[-1]["sort"],
                expires=payload["expires"]
                if payload
                else time.time() + c["cursor_ttl"],
            ),
            c["cursor_secret"],
        )
    else:
        with contextlib.suppress(Exception):
            b.os("DELETE", "/_search/point_in_time", {"pit_id": [pit]})
    groups = result.get("aggregations", {}).get("groups")
    return {
        "meta": {
            "generation": g,
            "search_build": (meta.get("_search_build") or {}).get("build"),
            **{k:v for k,v in scope.items() if k not in ("indexes", "scope_filter")},
            "complete": meta.get("complete", False),
            "count": total["value"],
            "count_relation": total["relation"],
            "per_page": per_page,
            "next_cursor": next_cursor,
        },
        "results": [selected(dict(details[h["_id"]], relevance_score=h.get("_score"))
                             if scores else details[h["_id"]], select) for h in hits],
        "group_by": groups,
    }


@app.get("/v1/works/classification")
def work_classification(
    request: Request,
    identifier: str = Query(..., max_length=2048),
    scheme: Literal["doi", "pmid", "pmcid", "openalex"] | None = None,
):
    params_only(request, ["identifier", "scheme"])
    from .search_scopes import catalog_path
    from .backend import sql_list
    meta = generation()
    g = meta["generation"]
    keys = resolve(g, "works", identifier, scheme)
    records = backend().details(g, "works", keys)
    if not records:
        raise HTTPException(404, "identifier not present in this local generation")
    path = catalog_path(g)
    catalog = json.loads(path.read_text()) if path.exists() else {}
    rows = {}
    complete = catalog.get("state") == "complete" and catalog.get("rule_version") == 2
    repairing = catalog.get("phase") == "unicode_repair"
    if catalog.get("rule_version") == 2 and not repairing:
        table = catalog["table"] if complete else catalog["facts_table"]
        # During extraction an unvisited work has no row; absence is never a negative label.
        if backend().ch("EXISTS TABLE " + table + " FORMAT JSONEachRow")[0]["result"]:
            rows = {r["id"]:r for r in backend().ch("SELECT id,reasons FROM " + table + " FINAL WHERE id IN " + sql_list(keys) + " FORMAT JSONEachRow")}
    return dict(rule_version=catalog.get("rule_version"), rules_signature=catalog.get("rules_signature"),
                catalog_complete=complete, results=[dict(id=record["id"], doi=record.get("doi"),
                    title=record.get("title") or record.get("display_name"),
                    classification=dict(label="earth_sciences" if rows.get(key,{}).get("reasons") else None,
                        earth_related=bool(rows[key]["reasons"]) if key in rows and (complete or rows[key]["reasons"]) else None,
                        state="repairing" if repairing else "complete" if complete else "provisional" if key in rows else "pending",
                        reasons=rows.get(key,{}).get("reasons", []))) for key,record in records.items()])


@app.get("/v1/works/lookup")
def lookup(
    request: Request,
    identifier: str,
    scheme: Literal["doi", "pmid", "pmcid", "openalex", "arxiv"] = "doi",
    select: str | None = None,
    include_overlay: bool = True,
    include_lithub: bool = False,
):
    params_only(request, ["identifier", "scheme", "select", "include_overlay", "include_lithub"])
    meta = generation()
    keys = resolve(meta["generation"], "works", identifier, scheme, include_overlay=include_overlay)
    return lookup_response(meta, "works", keys, select, include_overlay=include_overlay, include_lithub=include_lithub)


def _fetch_work_details(b, g, keys, include_overlay=True):
    if not keys:
        return {}
    if not include_overlay or not overlay_store.overlay_ready():
        base_keys = [k for k in keys if not str(k).startswith("OVL:")]
        return _cached_details(b, g, "works", base_keys) if base_keys else {}
    aliases = overlay_store.resolve_aliases(b, keys)
    targets = list(dict.fromkeys(aliases.values()))
    ovl_docs = overlay_store.fetch_overlay_works(b, targets)
    missing_base = [t for t in targets if t not in ovl_docs and not str(t).startswith("OVL:")]
    base_docs = _cached_details(b, g, "works", missing_base) if missing_base else {}
    combined = {}
    for orig, target in aliases.items():
        rec = ovl_docs.get(target) or base_docs.get(target)
        if rec is not None:
            combined[orig] = rec
            combined[target] = rec
    return combined


def resolve(g, e, value, scheme=None, include_overlay=True):
    b = backend()
    if e == "works" and scheme == "arxiv":
        norm_arxiv = overlay_store.normalize_arxiv_id(value)
        if not norm_arxiv:
            raise ValueError("invalid arXiv identifier")
        merged = []
        if include_overlay and overlay_store.overlay_ready():
            merged.extend(overlay_store.resolve_overlay_identifiers(b, "arxiv", [norm_arxiv]).get(norm_arxiv, []))
        # Also check arXiv DOI 10.48550/arxiv.<id> in frozen base snapshot
        arxiv_doi = f"10.48550/arxiv.{norm_arxiv}"
        base_hits = _cached_resolve_many(b, g, "works", "doi", [arxiv_doi]).get(arxiv_doi, [])
        for k in base_hits:
            if k not in merged:
                merged.append(k)
        return merged
    if e == "works" and scheme is None and isinstance(value, str) and value.strip().lower().startswith("arxiv:"):
        return resolve(g, e, value, scheme="arxiv", include_overlay=include_overlay)
    if scheme == "openalex" or (scheme is None and not doi(value)):
        key = canonical_id(value)
        if e == "works" and key.startswith("OVL:") and include_overlay and overlay_store.overlay_ready():
            key = overlay_store.resolve_alias(b, key)
        if (
            e
            not in [
                "works",
                "authors",
                "institutions",
                "sources",
                "publishers",
                "funders",
                "awards",
                "topics",
                "concepts",
            ]
            and "/" not in key
        ):
            key = e + "/" + key
        return [key]
    scheme = scheme or "doi"
    if scheme == "doi":
        value = doi(value)
        if not value:
            raise ValueError("invalid DOI")
    else:
        value = value.strip().rstrip("/").split("/")[-1].lower()
    cap = int(current_config().get("hot_cache_meta_entries", 8000))
    if isinstance(b, Backend) and cap > 0:
        mapped = hot_cache.get_resolve_many(
            str(_config_mod.ROOT), g, e, scheme, [value], cap,
            lambda missing: {missing[0]: b.resolve(g, e, scheme, missing[0])},
        )
        base_ids = mapped.get(value, [])
    else:
        base_ids = b.resolve(g, e, scheme, value)
    if e == "works" and include_overlay and overlay_store.overlay_ready():
        ovl_ids = overlay_store.resolve_overlay_identifiers(b, scheme, [value]).get(value, [])
        if ovl_ids:
            merged = list(ovl_ids)
            for k in base_ids:
                if k not in merged:
                    merged.append(k)
            return merged
    return base_ids


def lookup_response(meta, e, keys, select=None, include_overlay=True, include_lithub=False):
    if not keys:
        raise HTTPException(404, "identifier not present in this local generation")
    b = backend()
    eff_select = effective_work_select(select, include_lithub) if e == "works" else select
    if e == "works":
        details = _fetch_work_details(b, meta["generation"], keys, include_overlay=include_overlay)
        details = enrich_works(b, details, eff_select, include_lithub=include_lithub)
    else:
        details = _cached_details(b, meta["generation"], e, keys)
    if len(keys) > 1:
        return JSONResponse(
            {
                "status": "ambiguous",
                "generation": meta["generation"],
                "candidates": [
                    selected(details[k], eff_select) for k in keys[:100] if k in details
                ],
                "truncated": len(keys) > 100,
            },
            409,
        )
    if keys[0] not in details:
        raise HTTPException(404, "identifier not present in this local generation")
    return selected(details[keys[0]], eff_select)


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifiers: list[str] = Field(min_length=1, max_length=100)


@app.post("/v1/works/batch")
def batch(
    body: Batch,
    request: Request,
    select: str | None = None,
    include_overlay: bool = True,
    include_lithub: bool = False,
):
    params_only(request, ["select", "include_overlay", "include_lithub"])
    meta = generation()
    g = meta["generation"]
    eff_select = effective_work_select(select, include_lithub)
    out = []
    for identifier in body.identifiers:
        if len(identifier) > 2048:
            raise ValueError("identifier too long")
    b = backend()
    use_ovl = include_overlay and overlay_store.overlay_ready()
    dois = [doi(identifier) for identifier in body.identifiers]
    arxivs = [
        overlay_store.normalize_arxiv_id(identifier)
        if (not d and (identifier.strip().lower().startswith(("arxiv:", "https://arxiv.org/", "http://arxiv.org/")) or re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", identifier.strip())))
        else None
        for identifier, d in zip(body.identifiers, dois)
    ]
    doi_vals = [value for value in dois if value]
    base_doi_map = _cached_resolve_many(b, g, "works", "doi", doi_vals) if doi_vals else {}
    ovl_doi_map = overlay_store.resolve_overlay_identifiers(b, "doi", doi_vals) if (use_ovl and doi_vals) else {}
    arxiv_vals = [value for value in arxivs if value]
    ovl_arxiv_map = overlay_store.resolve_overlay_identifiers(b, "arxiv", arxiv_vals) if (use_ovl and arxiv_vals) else {}

    resolved = []
    for identifier, d_val, a_val in zip(body.identifiers, dois, arxivs):
        if d_val:
            keys = list(ovl_doi_map.get(d_val, []))
            for k in base_doi_map.get(d_val, []):
                if k not in keys:
                    keys.append(k)
            resolved.append(keys)
        elif a_val:
            resolved.append(list(ovl_arxiv_map.get(a_val, [])))
        else:
            cid = canonical_id(identifier)
            if use_ovl and cid.startswith("OVL:"):
                cid = overlay_store.resolve_alias(b, cid)
            resolved.append([cid])
    docs = _fetch_work_details(
        b, g, sorted({key for keys in resolved for key in keys}), include_overlay=include_overlay
    )
    docs = enrich_works(b, docs, eff_select, include_lithub=include_lithub)
    for identifier, keys in zip(body.identifiers, resolved):
        records = [selected(docs[key], eff_select) for key in keys if key in docs]
        out.append(
            {
                "input": identifier,
                "status": "not_found"
                if not records
                else "ambiguous"
                if len(records) > 1
                else "found",
                "results": records,
            }
        )
    return {"generation": g, "results": out}


def _normalize_orcid(value):
    import re

    cleaned = value.strip().rstrip("/")
    tail = cleaned.split("/")[-1]
    if re.fullmatch(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx]", tail):
        return tail.lower()
    return None


@app.post("/v1/authors/batch")
def authors_batch(body: Batch, request: Request, select: str | None = None):
    params_only(request, ["select"])
    meta = generation()
    g = meta["generation"]
    for identifier in body.identifiers:
        if len(identifier) > 2048:
            raise ValueError("identifier too long")
    b = backend()
    orcids = [_normalize_orcid(identifier) for identifier in body.identifiers]
    mapping = _cached_resolve_many(b, g, "authors", "orcid", [v for v in orcids if v]) if any(orcids) else {}
    resolved = [
        mapping.get(value, []) if value else [canonical_id(identifier)]
        for identifier, value in zip(body.identifiers, orcids)
    ]
    docs = _cached_details(
        b, g, "authors", sorted({key for keys in resolved for key in keys if key})
    )
    out = []
    for identifier, keys in zip(body.identifiers, resolved):
        records = [selected(docs[key], select) for key in keys if key in docs]
        out.append(
            {
                "input": identifier,
                "status": "not_found"
                if not records
                else "ambiguous"
                if len(records) > 1
                else "found",
                "results": records,
            }
        )
    return {"generation": g, "results": out}


def canonical_work(work_id):
    import re

    if not re.fullmatch(r"W[0-9]+", work_id):
        raise ValueError("citation routes require a canonical W numeric ID")
    return numeric_id(work_id)


def edge_list(work_id, direction, request, per_page, cursor, select, scope="record"):
    params_only(request, ["per_page", "cursor", "select", "scope"])
    n = canonical_work(work_id)
    c = config()
    b = backend()
    fp = fingerprint(
        dict(work_id=work_id, direction=direction, per_page=per_page, select=select, scope=scope)
    )
    last = 0
    expires = time.time() + c["cursor_ttl"]
    if cursor:
        p = decode_cursor(cursor, c["cursor_secret"])
        if p["query"] != fp:
            raise ValueError("cursor belongs to a different query")
        meta = read_generation(p["generation"])
        last = int(p["after"])
        expires = p["expires"]
    else:
        meta = generation()
    g = meta["generation"]
    if not b.details(g, "works", [work_id]):
        raise HTTPException(404, "work not present in local generation")
    fixed, other = ("citing", "cited") if direction == "out" else ("cited", "citing")
    table = "references_" + direction
    group_id_val = None
    members = [work_id]
    if scope == "group":
        from . import version_metrics

        group_id_val, members, _ = version_metrics.group_members(b, work_id)
        member_nums = sorted({numeric_id(m) for m in members if m.startswith("W") and m[1:].isdigit()}) or [n]
        num_csv = ",".join(str(x) for x in member_nums)
        rows = b.ch(
            f"SELECT DISTINCT {other} target FROM {database(g)}.{table} FINAL WHERE {fixed} IN ({num_csv}) AND {other}>{last} ORDER BY {other} LIMIT {per_page + 1} FORMAT JSONEachRow"
        )
    else:
        rows = b.ch(
            f"SELECT {other} target FROM {database(g)}.{table} FINAL WHERE {fixed}={n} AND {other}>{last} ORDER BY {other} LIMIT {per_page + 1} FORMAT JSONEachRow"
        )
    more = len(rows) > per_page
    rows = rows[:per_page]
    keys = ["W" + str(r["target"]) for r in rows]
    details = b.details(g, "works", keys)
    details = enrich_works(b, details, select)
    meta_out = {
        "generation": g,
        "complete": meta.get("complete", False),
        "scope": scope,
        "next_cursor": encode_cursor(
            dict(
                generation=g,
                query=fp,
                after=int(rows[-1]["target"]),
                expires=expires,
            ),
            c["cursor_secret"],
        )
        if more
        else None,
    }
    if scope == "group":
        meta_out["group_id"] = group_id_val
        meta_out["group_members"] = members
    return {
        "meta": meta_out,
        "results": [
            {
                "id": "https://openalex.org/" + key,
                "resolved": key in details,
                "work": selected(details[key], select) if key in details else None,
            }
            for key in keys
        ],
    }


@app.get("/v1/works/{work_id}/references")
def references(
    work_id: str,
    request: Request,
    per_page: int = Query(25, ge=1, le=100),
    cursor: str | None = None,
    select: str | None = None,
    scope: Literal["record", "group"] = "record",
):
    return edge_list(work_id, "out", request, per_page, cursor, select, scope=scope)


@app.get("/v1/works/{work_id}/citations")
def citations(
    work_id: str,
    request: Request,
    per_page: int = Query(25, ge=1, le=100),
    cursor: str | None = None,
    select: str | None = None,
    scope: Literal["record", "group"] = "record",
):
    return edge_list(work_id, "in", request, per_page, cursor, select, scope=scope)


@app.get("/v1/works/{work_id}/related-works")
def related_works(work_id: str, request: Request, select: str | None = None):
    params_only(request, ["select"])
    canonical_work(work_id)
    meta = generation()
    g = meta["generation"]
    b = backend()
    records = b.details(g, "works", [work_id])
    if work_id not in records:
        raise HTTPException(404, "work not present in local generation")
    keys = [canonical_id(value) for value in records[work_id].get("related_works") or []]
    details = b.details(g, "works", keys)
    return {
        "meta": {
            "generation": g,
            "complete": meta.get("complete", False),
            "method": "snapshot_related_works",
            "count": len(keys),
        },
        "results": [
            {
                "id": "https://openalex.org/" + key,
                "resolved": key in details,
                "work": selected(details[key], select) if key in details else None,
            }
            for key in keys
        ],
    }


@app.get("/v1/works/{work_id}/citation-counts")
def citation_counts(
    work_id: str,
    request: Request,
    scope: Literal["record", "group"] = "record",
):
    params_only(request, ["scope"])
    n = canonical_work(work_id)
    meta = generation()
    g = meta["generation"]
    b = backend()

    def _compute():
        records = _cached_details(b, g, "works", [work_id])
        if not records:
            raise HTTPException(404, "work not present")
        r = records[work_id]
        db = database(g)
        incoming = int(
            b.ch(
                f"SELECT count() n FROM {db}.references_in FINAL WHERE cited={n} FORMAT JSONEachRow"
            )[0]["n"]
        )
        outgoing = int(
            b.ch(
                f"SELECT count() n FROM {db}.references_out FINAL WHERE citing={n} FORMAT JSONEachRow"
            )[0]["n"]
        )
        resolved = int(
            b.ch(
                f"SELECT count() n FROM {db}.entities FINAL WHERE entity='works' AND id IN (SELECT concat('W',toString(cited)) FROM {db}.references_out FINAL WHERE citing={n}) FORMAT JSONEachRow"
            )[0]["n"]
        )
        from . import work_dedup_metrics
        dedup = work_dedup_metrics.lookup(b, [work_id]).get(work_id)
        out = {
            "generation": g,
            "complete": meta.get("complete", False),
            "cited_by_count": r.get("cited_by_count"),
            "local_cited_by_count": incoming,
            "dedup_cited_by_groups": dedup["dedup_cited_by_groups"] if dedup else incoming,
            "citing_dedup_reduction": dedup["citing_dedup_reduction"] if dedup else 0,
            "snapshot_counts_by_year": r.get("counts_by_year"),
            "raw_reference_array_length": len(r.get("referenced_works") or []),
            "unique_reference_edges": outgoing,
            "resolved_reference_targets": resolved,
        }
        if scope == "group":
            from . import version_metrics

            gid, members, metrics = version_metrics.group_members(b, work_id)
            member_nums = sorted({numeric_id(m) for m in members if m.startswith("W") and m[1:].isdigit()}) or [n]
            num_csv = ",".join(str(x) for x in member_nums)
            if metrics:
                group_in = int(metrics.get("group_cited_by_count", incoming))
                group_in_groups = int(metrics.get("group_cited_by_groups", group_in))
                group_out = int(metrics.get("group_referenced_works_count", outgoing))
            else:
                group_in = int(
                    b.ch(
                        f"SELECT uniqExact(citing) n FROM {db}.references_in FINAL WHERE cited IN ({num_csv}) FORMAT JSONEachRow"
                    )[0]["n"]
                )
                group_in_groups = None
                group_out = int(
                    b.ch(
                        f"SELECT uniqExact(cited) n FROM {db}.references_out FINAL WHERE citing IN ({num_csv}) FORMAT JSONEachRow"
                    )[0]["n"]
                )
            out.update(
                scope="group",
                group_id=gid,
                group_members=members,
                group_cited_by_count=group_in,
                group_cited_by_groups=group_in_groups,
                citing_dedup_reduction=(group_in - group_in_groups) if (group_in is not None and group_in_groups is not None) else None,
                group_unique_reference_edges=group_out,
                metrics_ready=bool(metrics),
            )
        return out

    cap = int(current_config().get("hot_cache_meta_entries", 8000))
    if isinstance(b, Backend) and cap > 0:
        from . import versions_reader

        vstatus = versions_reader.status()
        rel = vstatus.get("release") if vstatus.get("ready") else None
        return hot_cache.get_meta(
            ("citation_counts", str(_config_mod.ROOT), g, rel, work_id, scope),
            cap,
            _compute,
        )
    return _compute()


@app.get("/v1/works/{work_id:path}/citation-network")
def citation_network_route(
    work_id: str,
    request: Request,
    scope: Literal["record", "group"] = "record",
    max_references: int = Query(24, ge=1, le=60),
    max_citations: int = Query(24, ge=1, le=60),
    sort: Literal["impact", "recent"] = "impact",
    include_overlay: bool = True,
    include_lithub: bool = True,
):
    params_only(
        request,
        ["scope", "max_references", "max_citations", "sort", "include_overlay", "include_lithub"],
    )
    from . import citation_network

    meta = generation()
    return citation_network.build_citation_network(
        backend(),
        meta,
        work_id,
        fetch_details_fn=_fetch_work_details,
        resolve_fn=resolve,
        scope=scope,
        max_references=max_references,
        max_citations=max_citations,
        sort=sort,
        include_overlay=include_overlay,
        include_lithub=include_lithub,
    )


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doi: str | None = Field(None, max_length=2048)
    title: str | None = Field(None, max_length=2000)
    author: str | None = Field(None, max_length=500)
    year: int | None = Field(None, ge=1, le=9999)
    source: str | None = Field(None, max_length=500)


class Matches(BaseModel):
    model_config = ConfigDict(extra="forbid")
    references: list[Reference] = Field(min_length=1, max_length=20)


@app.post("/v1/references/match")
def match(body: Matches, request: Request, search_scope: str = "available"):
    params_only(request, ["search_scope"])
    from .search_scopes import validate_scope
    validate_scope(search_scope)
    meta = generation()
    g = meta["generation"]
    b = backend()
    output = []
    for ref in body.references:
        if ref.doi:
            keys = resolve(g, "works", ref.doi, "doi")
            docs = _fetch_work_details(b, g, keys)
            if keys and docs:
                output.append(
                    {
                        "status": "matched" if len(keys) == 1 else "ambiguous",
                        "method": "exact_doi",
                        "candidates": [
                            {"work": r, "score": None} for r in docs.values()
                        ],
                    }
                )
                continue
        if not ref.title:
            output.append({"status": "insufficient_information", "candidates": []})
            continue
        require_search(meta, "works")
        from .search_scopes import scope_info
        scope = scope_info(meta, "works", search_scope)
        q = query("works", ref.title, "title")
        boosts = [{"term": {"name_exact": {"value": normalize_title(ref.title), "boost": 4}}}]
        if ref.author:
            boosts.append({"nested": {"path": "authorships", "query": {"match": {
                "authorships.author_name": {"query": ref.author, "operator": "and", "boost": 3}}}}})
        if ref.year is not None:
            boosts.append({"term": {"publication_year": {"value": ref.year, "boost": 2}}})
        if ref.source:
            boosts.append({"match_phrase": {"source_name": {"query": ref.source, "boost": 1}}})
        q["query"] = {"bool": {"must": [q["query"]], "should": boosts, "filter": [scope["scope_filter"]] if scope.get("scope_filter") else []}}
        q.update(
            size=50,
            track_total_hits=False,
            timeout=str(config()["query_timeout"]) + "s",
        )
        if (meta.get("_search_build") or {}).get("engine") == "manticore":
            from .manticore_api import client, scope as manticore_scope, search_request
            tables = [s["index"] for s in manticore_scope(meta, "works", search_scope)]
            results = client().search(search_request("works", q, tables, 50,
                                      layout=meta["_search_build"].get("physical_layout", "legacy")))
            keys = [h["_source"]["original_id"] for h in results["hits"]["hits"]]
        else:
            results = b.os("POST", "/" + (scope["indexes"] or index(g, "works")) + "/_search", q)
            keys = [h["_id"] for h in results["hits"]["hits"]]
        docs = b.details(g, "works", keys)
        ranked = []
        for r in docs.values():
            score = (
                0.75
                * difflib.SequenceMatcher(
                    None, normalize_title(ref.title), normalize_title(r.get("title"))
                ).ratio()
            )
            if ref.year is not None and r.get("publication_year") is not None:
                score += 0.1 * max(0, 1 - abs(ref.year - r["publication_year"]) / 3)
            if ref.author:
                names = [
                    normalize_title(a.get("author", {}).get("display_name"))
                    for a in r.get("authorships") or []
                ]
                score += 0.1 * max(
                    [
                        difflib.SequenceMatcher(
                            None, normalize_title(ref.author), n
                        ).ratio()
                        for n in names
                    ]
                    or [0]
                )
            if ref.source:
                src = ((r.get("primary_location") or {}).get("source") or {}).get(
                    "display_name"
                )
                score += (
                    0.05
                    * difflib.SequenceMatcher(
                        None, normalize_title(ref.source), normalize_title(src)
                    ).ratio()
                )
            ranked.append({"score": round(score, 5), "work": r})
        ranked.sort(key=lambda x: x["score"], reverse=True)
        output.append(
            {
                "status": "candidates" if ranked else "not_found",
                "method": "uncalibrated_bibliographic_ranking",
                "candidates": ranked[:10],
            }
        )
    return {"generation": g, "search_scope": search_scope, "results": output}


@app.get("/v1/{entity}/lookup")
def entity_lookup(
    entity: str,
    request: Request,
    identifier: str = Query(..., max_length=2048),
    scheme: Literal[
        "doi", "pmid", "pmcid", "orcid", "ror", "issn", "openalex"
    ] = "openalex",
    select: str | None = None,
):
    params_only(request, ["identifier", "scheme", "select"])
    entity_ok(entity)
    meta = generation()
    return lookup_response(
        meta, entity, resolve(meta["generation"], entity, identifier, scheme), select
    )


# Greedy DOI/string-ID route is deliberately registered after graph and lookup routes.
@app.get("/v1/{entity}/{identifier:path}")
def detail(
    entity: str,
    identifier: str,
    request: Request,
    select: str | None = None,
    include_overlay: bool = True,
    include_lithub: bool = False,
):
    params_only(request, ["select", "include_overlay", "include_lithub"])
    entity_ok(entity)
    if include_lithub and entity != "works":
        raise ValueError("include_lithub applies only to works")
    meta = generation()
    return lookup_response(
        meta,
        entity,
        resolve(meta["generation"], entity, identifier, include_overlay=include_overlay),
        select,
        include_overlay=include_overlay,
        include_lithub=include_lithub,
    )


# Official plural paths are registered last to preserve all existing local routes.
@app.get("/{entity:openalex_entity}", tags=["OpenAlex compatible"], openapi_extra={
    "parameters": [{"name": name, "in": "query", "required": False,
        "schema": {"type": "integer" if name in ("page", "per_page", "sample", "seed") else "string"}}
        for name in sorted(official.PARAMS | {"search", "search.exact", "search.title", "search.title.exact",
            "search.title_and_abstract", "search.title_and_abstract.exact"}) if name not in ("api_key", "per-page", "group-by")]
})
def official_listing(entity: str, request: Request):
    from . import official

    entity_ok(entity)
    try:
        return official.execute(backend(), generation(), entity, official.parameters(request))
    except ValueError as error:
        return JSONResponse({"error": "Invalid query parameters", "message": str(error)}, 400)


@app.get("/{entity:openalex_entity}/{identifier:path}", tags=["OpenAlex compatible"], openapi_extra={
    "parameters": [{"name": "select", "in": "query", "schema": {"type": "string"}}]
})
def official_detail(entity: str, identifier: str, request: Request):
    from . import official

    entity_ok(entity)
    try:
        params = official.parameters(request)
        allowed = {"select", "api_key", "mailto", "include_overlay", "include_lithub"} if entity == "works" else {"select", "api_key", "mailto"}
        if set(params) - allowed:
            raise ValueError("single entity accepts " + ", ".join(sorted(allowed)))
        selected({}, params.get("select"))
        include_overlay = official._parse_bool_param(params, "include_overlay", True)
        include_lithub = official._parse_bool_param(params, "include_lithub", False)
        eff_select = effective_work_select(params.get("select"), include_lithub) if entity == "works" else params.get("select")
        meta = generation()
        if identifier == "random":
            result = official.execute(backend(), meta, entity, params | {"sample": "1"})
            if not result["results"]:
                raise HTTPException(404, "no entity present in this local generation")
            return result["results"][0]
        if entity == "works" and identifier.strip().lower().startswith("arxiv:"):
            keys = resolve(meta["generation"], "works", identifier, "arxiv", include_overlay=include_overlay)
            docs = _fetch_work_details(backend(), meta["generation"], keys, include_overlay=include_overlay)
            if not docs:
                raise HTTPException(404, "identifier not present in this local generation")
            docs = enrich_works(backend(), docs, eff_select, include_lithub=include_lithub)
            return selected(next(iter(docs.values())), eff_select)
        scheme, token = official.identifier(entity, identifier)
        if scheme == "openalex":
            if entity == "works" and token.startswith("OVL:") and include_overlay and overlay_store.overlay_ready():
                token = overlay_store.resolve_alias(backend(), token)
            keys = [token]
        elif scheme == "wikidata":
            mapping = backend().resolve_many(meta["generation"], entity, scheme, official.external_values(entity, scheme, [token]))
            keys = sorted({key for values in mapping.values() for key in values})
        else:
            keys = backend().resolve(meta["generation"], entity, scheme, token)
            if entity == "works" and include_overlay and overlay_store.overlay_ready():
                ovl_keys = overlay_store.resolve_overlay_identifiers(backend(), scheme, [token]).get(token, [])
                if ovl_keys:
                    keys = list(dict.fromkeys(ovl_keys + keys))
        if entity == "works":
            docs = _fetch_work_details(backend(), meta["generation"], keys, include_overlay=include_overlay)
            docs = enrich_works(backend(), docs, eff_select, include_lithub=include_lithub)
        else:
            docs = backend().details(meta["generation"], entity, keys)
        if not docs:
            raise HTTPException(404, "identifier not present in this local generation")
        # Official singleton semantics choose one record for a shared external ID.
        records = sorted(docs.values(), key=lambda r: (
            -int(scheme == "orcid" and (r.get("orcid") or "").lower().rstrip("/").endswith("/" + token)),
            -(r.get("works_count") or 0), r["id"],
        ))
        return selected(records[0], eff_select)
    except ValueError as error:
        return JSONResponse({"error": "Invalid query parameters", "message": str(error)}, 400)
