"""Zero-dependency in-process HTTP observability and slow-request tracking."""
from collections import defaultdict, deque
import os
import threading
import time

BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0)

_LOCK = threading.Lock()
_STARTED = time.time()
_REQUESTS = defaultdict(int)  # (route, method, status_class) -> count
_ERRORS = defaultdict(int)  # status_code -> count
_OVERLOAD_REJECTED = 0
_SLOW_TOTAL = 0
_LATENCY_COUNT = 0
_LATENCY_SUM = 0.0
_LATENCY_BUCKETS = [0 for _ in BUCKETS] + [0]  # last entry is +Inf
_RECENT_SLOW = deque(maxlen=50)


def _route_label(path: str) -> str:
    """Collapse high-cardinality ID segments so Prometheus labels stay bounded."""
    if path in ("/", "/healthz", "/readyz", "/status", "/capabilities", "/metrics"):
        return path
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "/"
    if parts[0] == "v1":
        if len(parts) >= 4 and parts[1] == "works" and parts[3] in (
            "references",
            "citations",
            "related-works",
            "citation-counts",
            "version-group",
            "version-candidates",
            "versions",
        ):
            return f"/v1/works/{{id}}/{parts[3]}"
        if len(parts) >= 3 and parts[1] == "exports":
            if len(parts) >= 4 and parts[3] == "files":
                return "/v1/exports/{job}/files/{name}"
            if len(parts) >= 4:
                return f"/v1/exports/{{job}}/{parts[3]}"
            return "/v1/exports/{job}"
        if len(parts) >= 3 and parts[1] == "version-groups":
            return "/v1/version-groups/{group_id}"
        if len(parts) == 3 and parts[2] in ("lookup", "batch", "classification", "works"):
            return "/" + "/".join(parts)
        if len(parts) >= 3:
            return f"/v1/{parts[1]}/{{id}}"
        return "/" + "/".join(parts)
    if len(parts) >= 2:
        return f"/{parts[0]}/{{id}}"
    return "/" + parts[0]


def record(method: str, path: str, status: int, duration_seconds: float, slow_threshold: float = 2.0):
    global _SLOW_TOTAL, _LATENCY_COUNT, _LATENCY_SUM
    route = _route_label(path)
    status_class = f"{status // 100}xx"
    dur = max(0.0, float(duration_seconds))
    with _LOCK:
        _REQUESTS[(route, method.upper(), status_class)] += 1
        if status >= 400:
            _ERRORS[status] += 1
        _LATENCY_COUNT += 1
        _LATENCY_SUM += dur
        for idx, bound in enumerate(BUCKETS):
            if dur <= bound:
                _LATENCY_BUCKETS[idx] += 1
        _LATENCY_BUCKETS[-1] += 1
        if slow_threshold > 0 and dur >= slow_threshold:
            _SLOW_TOTAL += 1
            _RECENT_SLOW.append(
                {
                    "time": time.time(),
                    "method": method.upper(),
                    "path": route,
                    "status": status,
                    "duration_seconds": round(dur, 4),
                }
            )


def record_overload():
    global _OVERLOAD_REJECTED
    with _LOCK:
        _OVERLOAD_REJECTED += 1
        _ERRORS[429] += 1


def reset():
    global _STARTED, _OVERLOAD_REJECTED, _SLOW_TOTAL, _LATENCY_COUNT, _LATENCY_SUM
    with _LOCK:
        _STARTED = time.time()
        _REQUESTS.clear()
        _ERRORS.clear()
        _OVERLOAD_REJECTED = 0
        _SLOW_TOTAL = 0
        _LATENCY_COUNT = 0
        _LATENCY_SUM = 0.0
        for i in range(len(_LATENCY_BUCKETS)):
            _LATENCY_BUCKETS[i] = 0
        _RECENT_SLOW.clear()


def _cache_stats():
    try:
        from . import hot_cache

        return hot_cache.stats()
    except Exception:
        return {}


def snapshot_json(inflight: int = 0, worker_pid: int | None = None) -> dict:
    with _LOCK:
        requests_by_route = [
            {"route": r, "method": m, "status_class": sc, "count": c}
            for (r, m, sc), c in sorted(_REQUESTS.items())
        ]
        errors = {str(k): v for k, v in sorted(_ERRORS.items())}
        buckets = {str(b): _LATENCY_BUCKETS[i] for i, b in enumerate(BUCKETS)}
        buckets["+Inf"] = _LATENCY_BUCKETS[-1]
        data = {
            "worker_pid": worker_pid or os.getpid(),
            "uptime_seconds": round(max(0.0, time.time() - _STARTED), 2),
            "inflight": inflight,
            "requests_total": _LATENCY_COUNT,
            "requests_by_route": requests_by_route,
            "errors_by_status": errors,
            "overload_rejected_total": _OVERLOAD_REJECTED,
            "slow_requests_total": _SLOW_TOTAL,
            "latency_sum_seconds": round(_LATENCY_SUM, 6),
            "latency_buckets": buckets,
            "recent_slow_requests": list(_RECENT_SLOW),
            "hot_cache": _cache_stats(),
        }
    return data


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(inflight: int = 0, worker_pid: int | None = None) -> str:
    pid = str(worker_pid or os.getpid())
    snap = snapshot_json(inflight=inflight, worker_pid=int(pid))
    lines = [
        "# HELP openalex_api_uptime_seconds Worker process uptime in seconds.",
        "# TYPE openalex_api_uptime_seconds gauge",
        f'openalex_api_uptime_seconds{{worker_pid="{pid}"}} {snap["uptime_seconds"]}',
        "# HELP openalex_api_inflight_requests Current in-flight HTTP requests in this worker.",
        "# TYPE openalex_api_inflight_requests gauge",
        f'openalex_api_inflight_requests{{worker_pid="{pid}"}} {snap["inflight"]}',
        "# HELP openalex_api_requests_total Total HTTP requests handled by this worker.",
        "# TYPE openalex_api_requests_total counter",
    ]
    for row in snap["requests_by_route"]:
        lines.append(
            f'openalex_api_requests_total{{worker_pid="{pid}",route="{_esc(row["route"])}",'
            f'method="{_esc(row["method"])}",status_class="{_esc(row["status_class"])}"}} {row["count"]}'
        )
    lines.extend(
        [
            "# HELP openalex_api_errors_total Total HTTP error responses by status code.",
            "# TYPE openalex_api_errors_total counter",
        ]
    )
    for code, count in snap["errors_by_status"].items():
        lines.append(f'openalex_api_errors_total{{worker_pid="{pid}",status="{_esc(code)}"}} {count}')
    lines.extend(
        [
            "# HELP openalex_api_overload_rejected_total Requests rejected by per-worker concurrency guard.",
            "# TYPE openalex_api_overload_rejected_total counter",
            f'openalex_api_overload_rejected_total{{worker_pid="{pid}"}} {snap["overload_rejected_total"]}',
            "# HELP openalex_api_slow_requests_total Requests exceeding slow_query_seconds threshold.",
            "# TYPE openalex_api_slow_requests_total counter",
            f'openalex_api_slow_requests_total{{worker_pid="{pid}"}} {snap["slow_requests_total"]}',
            "# HELP openalex_api_request_duration_seconds Request latency histogram.",
            "# TYPE openalex_api_request_duration_seconds histogram",
        ]
    )
    for b in BUCKETS:
        lines.append(
            f'openalex_api_request_duration_seconds_bucket{{worker_pid="{pid}",le="{b}"}} {snap["latency_buckets"][str(b)]}'
        )
    lines.append(
        f'openalex_api_request_duration_seconds_bucket{{worker_pid="{pid}",le="+Inf"}} {snap["latency_buckets"]["+Inf"]}'
    )
    lines.append(f'openalex_api_request_duration_seconds_sum{{worker_pid="{pid}"}} {snap["latency_sum_seconds"]}')
    lines.append(f'openalex_api_request_duration_seconds_count{{worker_pid="{pid}"}} {snap["requests_total"]}')

    cache = snap.get("hot_cache") or {}
    if cache:
        lines.extend(
            [
                "# HELP openalex_api_cache_hits_total In-process hot cache hits by bucket.",
                "# TYPE openalex_api_cache_hits_total counter",
            ]
        )
        for name, item in sorted(cache.items()):
            lines.append(f'openalex_api_cache_hits_total{{worker_pid="{pid}",cache="{_esc(name)}"}} {item.get("hits", 0)}')
        lines.extend(
            [
                "# HELP openalex_api_cache_misses_total In-process hot cache misses by bucket.",
                "# TYPE openalex_api_cache_misses_total counter",
            ]
        )
        for name, item in sorted(cache.items()):
            lines.append(f'openalex_api_cache_misses_total{{worker_pid="{pid}",cache="{_esc(name)}"}} {item.get("misses", 0)}')
        lines.extend(
            [
                "# HELP openalex_api_cache_entries Current entries in in-process hot cache.",
                "# TYPE openalex_api_cache_entries gauge",
            ]
        )
        for name, item in sorted(cache.items()):
            lines.append(f'openalex_api_cache_entries{{worker_pid="{pid}",cache="{_esc(name)}"}} {item.get("entries", 0)}')
    return "\n".join(lines) + "\n"
