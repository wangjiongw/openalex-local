from pathlib import Path
import json, os, re, secrets, tempfile, threading, time, logging

CODE_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = Path(__file__).resolve().parent / "resources"
ROOT = Path(os.environ.get("OPENALEX_HOME", Path.cwd())).expanduser().resolve()

ENTITIES = (
    "works authors institutions sources publishers funders awards topics keywords concepts domains fields subfields countries continents languages licenses institution-types source-types work-types sdgs"
).split()
DEFAULT = dict(
    snapshot=str(ROOT.parent / "openalex-snapshot"),
    host="0.0.0.0",
    port=8088,
    ch_url="http://127.0.0.1:18123",
    os_url="http://127.0.0.1:19200",
    cpus=min(8, os.cpu_count() or 1),
    memory_gib=16,
    version_memory_gib=64,
    disk_budget_gib=None,
    min_free_gib=1,
    disk_emergency_gib=300,
    disk_pause_gib=500,
    disk_emergency_stop_engines=False,
    disk_usage_scan_interval=1800,
    execution_profile="community",
    auth_required=True,
    concurrency=0,  # Zero disables caller concurrency rejection.
    per_worker_concurrency=0,  # Zero disables explicit per-worker overload guard.
    qps=0,  # Zero disables per-key rate limiting.
    burst=10,
    api_workers=1,
    export_workers=2,
    catalog_workers=8,
    catalog_batch_rows=10000,
    export_batch_rows=1000,
    export_shard_rows=100000,
    query_timeout=15,
    cursor_ttl=600,
    config_cache_ttl=2.0,
    manifest_cache_ttl=2.0,
    slow_query_seconds=2.0,
    min_nofile_warning=32768,
    hot_cache_entries=2000,
    hot_cache_meta_entries=8000,
    batch_size=1000,
    opensearch_heap_gib=16,
    clickhouse_memory_gib=8,
    clickhouse_mark_cache_gib=4,
    clickhouse_uncompressed_cache_gib=8,
    clickhouse_reader_memory_gib=8,
    clickhouse_reader_max_threads=4,
    clickhouse_background_pool_size=8,
    workers=4,
    search_engine="manticore",
    manticore_workers=4,
    manticore_max_threads_per_query=2,
    manticore_broad_threads=32,
    manticore_authorship_threads=0,  # Zero preserves min(96, available_cpus).
    manticore_observation_seconds=0,
    manticore_query_log=False,
    manticore_log_max_bytes=64 * 1024**2,
    manticore_startup_timeout=600,
    auto_restart_services=["api", "export-worker", "overlay-worker", "monitor"],
    restart_max_attempts=3,
    restart_window_seconds=600,
    restart_backoff_seconds=5,
    overlay_enabled=False,
    overlay_ingest_api_keys=[],
    overlay_allowed_handoff_roots=[],
    overlay_database="oa_overlay",
    overlay_manticore_table="oa_overlay_works_rt",
    ui_brand_emblem="OA",
    ui_brand_title="OpenAlex Local",
    ui_brand_subtitle="本地文献检索与引文工作台",
    ui_public_lithub_url="",
    ui_public_lithub_label="关联文献馆藏",
)

DEPRECATED_MANTICORE_KEYS = (
    "opensearch_heap_gib",
    "opensearch_processors",
    "os_url",
    "os_transport_port",
    "search_bulk_bytes",
    "search_workers",
    "search_bulk_concurrency",
    "compatibility_mode",
)

_CONFIG_LOCK = threading.Lock()
_CONFIG_CACHE = None


def clear_config_cache():
    global _CONFIG_CACHE
    with _CONFIG_LOCK:
        _CONFIG_CACHE = None


def atomic_json(path, value, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        d = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    if path.name == "local.json":
        clear_config_cache()
    elif path.name in (
        "active.json",
        "generation.json",
        "search-active.json",
        "build.json",
        "versions-active.json",
        "arxiv-active.json",
        "overlay-active.json",
    ):
        try:
            from . import hot_cache

            hot_cache.clear_manifests()
        except Exception:
            pass


def config():
    p = ROOT / "config/local.json"
    for attempt in range(4):
        try:
            value = DEFAULT | json.loads(p.read_text())
            if type(value["auth_required"]) is not bool:
                raise ValueError("auth_required must be a boolean")
            return value
        except FileNotFoundError:
            if attempt == 3:
                raise RuntimeError("Run ./oa init first; config/local.json is unavailable") from None
            # Shared storage can briefly hide the destination of an atomic replacement.
            logging.getLogger(__name__).warning("Config read temporarily missing; retry %d/3", attempt + 1)
            time.sleep((.05, .2, .5)[attempt])


def cached_config(ttl=None):
    """Thread-safe stat+TTL cached config reader for request hot paths."""
    global _CONFIG_CACHE
    p = ROOT / "config/local.json"
    key = str(p)
    now = time.monotonic()
    with _CONFIG_LOCK:
        entry = _CONFIG_CACHE
        if entry is not None and entry["path"] == key and now < entry["expires"]:
            return dict(entry["value"])
    try:
        st = p.stat()
        sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    with _CONFIG_LOCK:
        entry = _CONFIG_CACHE
        if entry is not None and entry["path"] == key and sig is not None and entry["sig"] == sig:
            effective_ttl = entry["ttl"] if ttl is None else float(ttl)
            entry["expires"] = now + max(0.0, effective_ttl)
            return dict(entry["value"])
    value = config()
    effective_ttl = float(value.get("config_cache_ttl", 2.0) if ttl is None else ttl)
    if effective_ttl > 0:
        try:
            st = p.stat()
            sig = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        with _CONFIG_LOCK:
            _CONFIG_CACHE = {
                "path": key,
                "sig": sig,
                "ttl": effective_ttl,
                "expires": time.monotonic() + effective_ttl,
                "value": dict(value),
            }
    return value


def _sanitize_public_url(raw_url):
    if not raw_url or not isinstance(raw_url, str):
        return ""
    s = raw_url.strip().rstrip("/")
    if not s:
        return ""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(s)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    clean_path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme, netloc, clean_path, "", ""))


def ui_config(cfg=None):
    """Return sanitized public UI branding and optional sibling LitHub portal URL."""
    c = cached_config() if cfg is None else cfg
    nested = c.get("ui") if isinstance(c.get("ui"), dict) else {}

    def _pick_str(nested_key, flat_key, default_val, max_len=80):
        val = nested.get(nested_key) if nested_key in nested else c.get(flat_key, default_val)
        if not isinstance(val, str) or not val.strip():
            return default_val
        return val.strip()[:max_len]

    raw_url = nested.get("public_lithub_url") if "public_lithub_url" in nested else c.get("ui_public_lithub_url", "")
    return {
        "brand_emblem": _pick_str("brand_emblem", "ui_brand_emblem", "OA", max_len=8),
        "brand_title": _pick_str("brand_title", "ui_brand_title", "OpenAlex Local", max_len=48),
        "brand_subtitle": _pick_str("brand_subtitle", "ui_brand_subtitle", "本地文献检索与引文工作台", max_len=64),
        "public_lithub_url": _sanitize_public_url(raw_url),
        "public_lithub_label": _pick_str("public_lithub_label", "ui_public_lithub_label", "关联文献馆藏", max_len=48),
    }


def audit_config(value=None, raw=None):
    """Validate configuration values and surface deprecated or risky settings."""
    errors = []
    warnings = []
    deprecated = []
    p = ROOT / "config/local.json"
    if raw is None and value is None and p.exists():
        try:
            raw = json.loads(p.read_text())
        except (OSError, ValueError) as exc:
            return {"ok": False, "errors": [f"cannot parse config/local.json: {exc}"], "warnings": [], "deprecated": []}
    if value is None:
        try:
            value = config()
        except Exception as exc:
            return {"ok": False, "errors": [str(exc)], "warnings": [], "deprecated": []}
    if raw is None:
        raw = value

    def check_bool(name):
        if type(value.get(name)) is not bool:
            errors.append(f"{name} must be a boolean")

    def check_num(name, minimum, maximum=None, allow_float=False):
        v = value.get(name)
        ok_type = isinstance(v, (int, float)) and type(v) is not bool if allow_float else type(v) is int
        if not ok_type or v < minimum or (maximum is not None and v > maximum):
            bounds = f">={minimum}" + (f" and <={maximum}" if maximum is not None else "")
            errors.append(f"{name} must be a {'number' if allow_float else 'integer'} {bounds}")

    for flag in ("auth_required", "disk_emergency_stop_engines", "manticore_query_log", "overlay_enabled"):
        check_bool(flag)
    check_num("port", 1, 65535)
    check_num("api_workers", 1, 256)
    check_num("export_workers", 1, 64)
    check_num("cpus", 1)
    check_num("memory_gib", 1)
    check_num("clickhouse_memory_gib", 1)
    check_num("clickhouse_mark_cache_gib", 1)
    check_num("clickhouse_uncompressed_cache_gib", 1)
    check_num("clickhouse_reader_memory_gib", 1)
    check_num("clickhouse_reader_max_threads", 1)
    check_num("clickhouse_background_pool_size", 1)
    check_num("manticore_workers", 1)
    check_num("manticore_max_threads_per_query", 0)
    check_num("manticore_broad_threads", 1)
    check_num("manticore_authorship_threads", 0)
    check_num("manticore_log_max_bytes", 1024 * 1024)
    check_num("manticore_startup_timeout", 10)
    check_num("per_worker_concurrency", 0)
    check_num("concurrency", 0)
    check_num("qps", 0, allow_float=True)
    check_num("query_timeout", 0.01, allow_float=True)
    check_num("config_cache_ttl", 0, allow_float=True)
    check_num("manifest_cache_ttl", 0, allow_float=True)
    check_num("slow_query_seconds", 0, allow_float=True)
    check_num("hot_cache_entries", 0)
    check_num("hot_cache_meta_entries", 0)
    check_num("disk_usage_scan_interval", 0)
    check_num("disk_emergency_gib", 0)
    check_num("disk_pause_gib", 0)
    check_num("restart_max_attempts", 0)
    check_num("restart_window_seconds", 1)
    check_num("restart_backoff_seconds", 0, allow_float=True)
    check_num("min_nofile_warning", 1024)

    if isinstance(value.get("api_workers"), int) and value["api_workers"] > 1:
        if (value.get("qps") or 0) > 0 or (value.get("concurrency") or 0) > 0:
            errors.append("api_workers > 1 requires qps=0 and concurrency=0; use per_worker_concurrency for multi-worker admission control")

    if value.get("disk_emergency_stop_engines") is True:
        warnings.append("disk_emergency_stop_engines=true allows monitor to stop online ClickHouse/Manticore during shared-disk pressure")
    if value.get("manticore_query_log") is True:
        warnings.append("manticore_query_log=true logs every Manticore query; ensure log rotation and temporary disk headroom")
    if value.get("auth_required") is False:
        warnings.append("auth_required=false disables API key authentication for this deployment")

    ovl_nested = value.get("overlay")
    if ovl_nested is not None and not isinstance(ovl_nested, dict):
        errors.append("overlay must be a JSON object when provided")
    else:
        ovl_nested = ovl_nested or {}
        ovl_enabled = ovl_nested.get("enabled", value.get("overlay_enabled", False))
        if type(ovl_enabled) is not bool:
            errors.append("overlay.enabled must be a boolean")
        ovl_keys = ovl_nested.get("ingest_api_keys", value.get("overlay_ingest_api_keys", []))
        if not isinstance(ovl_keys, list) or any(not isinstance(k, str) for k in ovl_keys):
            errors.append("overlay.ingest_api_keys must be a list of strings")
        ovl_roots = ovl_nested.get("allowed_handoff_roots", value.get("overlay_allowed_handoff_roots", []))
        if not isinstance(ovl_roots, list) or any(not isinstance(r, str) for r in ovl_roots):
            errors.append("overlay.allowed_handoff_roots must be a list of strings")
        if ovl_enabled is True and not [k for k in (ovl_keys or []) if isinstance(k, str) and k.strip()]:
            warnings.append("overlay.enabled=true with empty ingest_api_keys stays fail-closed (HTTP 503)")

    ui_nested = value.get("ui")
    if ui_nested is not None and not isinstance(ui_nested, dict):
        errors.append("ui must be a JSON object when provided")
    else:
        ui_nested = ui_nested or {}
        raw_lh = ui_nested.get("public_lithub_url", value.get("ui_public_lithub_url", ""))
        if not isinstance(raw_lh, str):
            errors.append("ui.public_lithub_url must be a string")
        elif raw_lh.strip() and not _sanitize_public_url(raw_lh):
            errors.append("ui.public_lithub_url must be a valid http:// or https:// URL")
        raw_lh_label = ui_nested.get("public_lithub_label", value.get("ui_public_lithub_label", ""))
        if not isinstance(raw_lh_label, str):
            errors.append("ui.public_lithub_label must be a string")

    if "cpu_affinity" in value and value["cpu_affinity"] is not None:
        aff = value["cpu_affinity"]
        if not isinstance(aff, list) or not aff or any(type(x) is not int or x < 0 for x in aff):
            errors.append("cpu_affinity must be a non-empty list of non-negative CPU integers")
        else:
            try:
                allowed = os.sched_getaffinity(0)
                missing = sorted(set(aff) - allowed)
                if missing:
                    warnings.append(
                        f"cpu_affinity includes {len(missing)} CPU(s) unavailable on this host; supervisor will intersect/fallback safely"
                    )
            except OSError:
                pass

    if value.get("search_engine", "manticore") == "manticore":
        for legacy_key in DEPRECATED_MANTICORE_KEYS:
            if legacy_key in raw:
                deprecated.append(legacy_key)
        if deprecated:
            warnings.append("deprecated OpenSearch/legacy keys present in config/local.json: " + ", ".join(deprecated))

    return {"ok": not errors, "errors": errors, "warnings": warnings, "deprecated": deprecated}


def init():
    for sub in [
        "config",
        "reports",
        "var/log",
        "var/run",
        "var/data",
        "var/generations",
        "var/engines",
        "var/downloads",
    ]:
        (ROOT / sub).mkdir(parents=True, exist_ok=True)
    p = ROOT / "config/local.json"
    if not p.exists():
        initial = {k: v for k, v in DEFAULT.items() if k not in DEPRECATED_MANTICORE_KEYS}
        atomic_json(
            p,
            initial
            | dict(
                api_keys=[secrets.token_urlsafe(32)],
                cursor_secret=secrets.token_hex(32),
                ch_admin_password=secrets.token_urlsafe(24),
                ch_reader_password=secrets.token_urlsafe(24),
            ),
        )
    return p


def generation_name(value):
    if not re.fullmatch("[a-z][a-z0-9_]{0,47}", value):
        raise ValueError("generation must match [a-z][a-z0-9_]{0,47}")
    return value


def generation_path(value):
    return ROOT / "var/generations" / generation_name(value)


def read_generation(value):
    return json.loads((generation_path(value) / "generation.json").read_text())


def active():
    p = ROOT / "var/active.json"
    if not p.exists():
        raise RuntimeError(
            "No published generation; import, validate and publish first"
        )
    return read_generation(json.loads(p.read_text())["generation"])


def search_is_active(g):
    pointer = ROOT / "var/active.json"
    return (pointer.exists() and json.loads(pointer.read_text())["generation"] == g
            and not read_generation(g).get("metadata_only", False))
