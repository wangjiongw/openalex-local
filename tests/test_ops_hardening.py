"""Tests for v0.8.1 operational hardening, observability, and Agent concurrency controls."""
import asyncio
import contextlib
import io
import json
import signal
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from openalex_api import (
    api,
    config as cfg_mod,
    diagnostics,
    hot_cache,
    manage,
    manticore_api,
    manticore_runtime,
    observability,
)
from openalex_api.backend import Backend


def test_stateless_service_auto_restarts_bounded_and_stateful_does_not(tmp_path, monkeypatch):
    (tmp_path / "var/log").mkdir(parents=True)
    (tmp_path / "var/run").mkdir()
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "lock", lambda p: contextlib.nullcontext())
    monkeypatch.setattr(
        manage,
        "config",
        lambda: {
            "cpus": 2,
            "memory_gib": 1024,
            "auto_restart_services": ["api", "export-worker", "monitor"],
            "restart_max_attempts": 2,
            "restart_window_seconds": 600,
            "restart_backoff_seconds": 0,
        },
    )
    own = NS(cpu_affinity=lambda *a: [0, 1], create_time=lambda: 1.0)
    monkeypatch.setattr(manage, "psutil", NS(Process=lambda *a: own))
    monkeypatch.setattr(manage, "command", lambda *a: (["fake"], {}))
    monkeypatch.setattr(manage, "signal", NS(SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT, SIGKILL=signal.SIGKILL, signal=lambda *a: None))
    monkeypatch.setattr(manage, "resource_status", lambda **kw: {"total_rss_bytes": 0, "services": {}})
    monkeypatch.setattr(manage.diagnostics, "incident", lambda *a, **k: "/evidence")

    launches = []

    def fake_popen(*a, **k):
        c = NS(pid=1000 + len(launches), stdout=io.BytesIO(b""), returncode=1)
        c.poll = lambda: c.returncode
        launches.append(c)
        return c

    monkeypatch.setattr(manage.subprocess, "Popen", fake_popen)
    manage.supervise("api")
    # Initial launch + 2 restarts = 3 total attempts, then marked failed & restart_exhausted
    assert len(launches) == 3
    saved = json.loads((tmp_path / "var/run/api.json").read_text())
    assert saved["state"] == "failed"
    assert saved["restart_exhausted"] is True
    assert saved["restart_count"] == 2
    assert saved["app_version"] == __import__("openalex_api").__version__

    # Stateful engine clickhouse must NEVER auto-restart even if listed
    launches.clear()
    manage.supervise("clickhouse")
    assert len(launches) == 1
    ch_saved = json.loads((tmp_path / "var/run/clickhouse.json").read_text())
    assert ch_saved["state"] == "stopped" and ch_saved["restart_count"] == 0


def test_cpu_affinity_intersects_and_falls_back_safely(tmp_path, monkeypatch):
    (tmp_path / "var/log").mkdir(parents=True)
    (tmp_path / "var/run").mkdir()
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "lock", lambda p: contextlib.nullcontext())
    monkeypatch.setattr(
        manage,
        "config",
        lambda: {"cpus": 2, "memory_gib": 1024, "cpu_affinity": [99, 100], "auto_restart_services": []},
    )
    applied = []

    class FakeProc:
        def create_time(self):
            return 1.0

        def cpu_affinity(self, val=None):
            if val is not None:
                applied.append(list(val))
            return [0, 1, 2, 3]

    monkeypatch.setattr(manage, "psutil", NS(Process=lambda *a: FakeProc()))
    monkeypatch.setattr(manage, "command", lambda *a: (["fake"], {}))
    monkeypatch.setattr(manage, "signal", NS(SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT, SIGKILL=signal.SIGKILL, signal=lambda *a: None))
    monkeypatch.setattr(manage, "resource_status", lambda **kw: {"total_rss_bytes": 0, "services": {}})
    c = NS(pid=2000, stdout=io.BytesIO(b""), returncode=0)
    c.poll = lambda: 0
    monkeypatch.setattr(manage.subprocess, "Popen", lambda *a, **k: c)
    manage.supervise("monitor")
    assert applied == [[0, 1]]


def test_workspace_claim_enforced_for_throughput96(tmp_path, monkeypatch):
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "config", lambda: {"execution_profile": "throughput96"})
    from openalex_api import workspace

    claimed = Mock(side_effect=RuntimeError("owned by another host"))
    monkeypatch.setattr(workspace, "claim", claimed)
    with pytest.raises(RuntimeError, match="owned by another host"):
        manage.start("clickhouse")
    claimed.assert_called_once()


def test_manticore_runtime_logging_strips_query_log_and_rotates(tmp_path, monkeypatch):
    conf = tmp_path / "manticore.conf"
    conf.write_text("searchd {\n listen = 127.0.0.1:19308:http\n log = /tmp/s.log\n query_log = /tmp/q.log\n threads = 4\n}\n")
    monkeypatch.setattr(manticore_runtime, "config", lambda: {"manticore_query_log": False})
    manticore_runtime.configure_logging(conf)
    assert "query_log" not in conf.read_text()

    log = tmp_path / "searchd.log"
    log.write_bytes(b"x" * 2048)
    signals = []
    monkeypatch.setattr(manticore_runtime.os, "kill", lambda pid, sig: signals.append((pid, sig)))
    rotated = manticore_runtime.rotate_logs_once(tmp_path, max_bytes=1024, pid=4321)
    assert rotated == ["searchd.log"]
    assert (tmp_path / "searchd.log.1").read_bytes() == b"x" * 2048
    assert signals == [(4321, signal.SIGUSR1)]


def test_diagnostics_backend_snapshot_probes_manticore_not_opensearch(monkeypatch):
    monkeypatch.setattr(
        cfg_mod,
        "config",
        lambda: {
            "search_engine": "manticore",
            "ch_url": "http://ch:18123",
            "ch_reader_password": "secret",
            "manticore_url": "http://mc:19308",
            "os_url": "http://os:19200",
        },
    )
    urls = []

    def handle(r):
        urls.append(str(r.url))
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "Client", lambda **kw: client)
    result = diagnostics.backend_snapshot(canary=False)
    assert "clickhouse" in result and "manticore_status" in result and "manticore_tables" in result
    assert "opensearch" not in result
    assert all("19200" not in u for u in urls)


def test_prune_state_and_version_drift(tmp_path, monkeypatch):
    run_dir = tmp_path / "var/run"
    run_dir.mkdir(parents=True)
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    (run_dir / "api.json").write_text(json.dumps({"pid": 111, "app_version": "0.6.0"}))
    (run_dir / "monitor.json").write_text(json.dumps({"pid": 222}))
    (run_dir / "build-old.json").write_text(json.dumps({"pid": 333, "state": "stopped", "exit_code": 0}))
    (run_dir / "disk-usage.json").write_text(json.dumps({"bytes": 100}))

    monkeypatch.setattr(manage, "identity", lambda p, child=False: object() if (not child and p.stem in ("api", "monitor")) else None)
    drift = manage.version_drift()
    assert drift["api"]["running_version"] == "0.6.0"
    assert drift["monitor"]["running_version"] == "unknown/legacy"

    preview = manage.prune_state(apply=False)
    assert preview["files"] == ["build-old.json"]
    assert (run_dir / "build-old.json").exists()

    applied = manage.prune_state(apply=True)
    assert applied["files"] == ["build-old.json"]
    assert not (run_dir / "build-old.json").exists()
    assert (run_dir / "archive/build-old.json").exists()
    assert (run_dir / "api.json").exists() and (run_dir / "disk-usage.json").exists()


def test_manticore_broad_and_authorship_threads_are_configurable(monkeypatch):
    monkeypatch.setattr(
        manticore_api,
        "config",
        lambda: {"manticore_broad_threads": 10, "manticore_authorship_threads": 20},
    )
    body = {"query": {"multi_match": {"query": "climate", "fields": ["name^3", "abstract"]}}, "sort": [{"_score": {"order": "desc"}}]}
    req = manticore_api.search_request("works", body, ["works_0"], 10)
    assert req["options"]["threads"] == 10

    from openalex_api.query import query as build_query

    body_auth = build_query("works", "", "all", "author:A1", "all", None, None, "")
    req_auth = manticore_api.search_request("works", body_auth, ["works_0"], 10)
    assert req_auth["options"]["threads"] == 20


def test_hot_cache_partial_hit_and_disable():
    hot_cache.clear()
    calls = []

    def loader(missing):
        calls.append(list(missing))
        return {k: {"id": k, "title": "T-" + k} for k in missing}

    r1 = hot_cache.get_details("/w", "g1", "works", ["W1", "W2"], 100, loader)
    assert r1["W1"]["title"] == "T-W1" and calls == [["W1", "W2"]]
    # Mutate returned dict to confirm cache isolation
    r1["W1"]["title"] = "MUTATED"
    r2 = hot_cache.get_details("/w", "g1", "works", ["W1", "W3"], 100, loader)
    assert r2["W1"]["title"] == "T-W1" and r2["W3"]["title"] == "T-W3"
    assert calls == [["W1", "W2"], ["W3"]]
    st = hot_cache.stats()["details"]
    assert st["hits"] == 1 and st["misses"] == 3

    # Disabled when capacity=0
    calls.clear()
    hot_cache.get_details("/w", "g1", "works", ["W1"], 0, loader)
    assert calls == [["W1"]]


def test_metrics_endpoint_and_per_worker_overload_guard(monkeypatch):
    observability.reset()
    cfg = cfg_mod.DEFAULT | {
        "auth_required": False,
        "qps": 0,
        "concurrency": 0,
        "per_worker_concurrency": 1,
        "query_timeout": 5,
        "slow_query_seconds": 0.01,
    }
    monkeypatch.setattr(api, "config", lambda: cfg)
    original = api.app.router.routes[:]

    @api.app.get("/__test_metrics_slow")
    async def slow_ep():
        await asyncio.sleep(0.03)
        return {"ok": True}

    try:
        with TestClient(api.app) as client:
            r = client.get("/__test_metrics_slow")
            assert r.status_code == 200
            m_prom = client.get("/metrics")
            assert m_prom.status_code == 200
            assert "openalex_api_requests_total" in m_prom.text
            assert "openalex_api_slow_requests_total" in m_prom.text
            m_json = client.get("/metrics?format=json").json()
            assert m_json["slow_requests_total"] >= 1
            assert m_json["requests_total"] >= 1

            # Simulate in-flight already at per_worker_concurrency limit -> fast 429
            monkeypatch.setattr(api, "inflight", 1)
            r429 = client.get("/metrics?format=json")
            assert r429.status_code == 429
            assert r429.headers.get("Retry-After") == "1"
            monkeypatch.setattr(api, "inflight", 0)
            m_after = client.get("/metrics?format=json").json()
            assert m_after["overload_rejected_total"] == 1
    finally:
        api.app.router.routes[:] = original


def test_cli_config_audit_state_prune_and_index_status(tmp_path, monkeypatch, capsys):
    from openalex_api import cli

    monkeypatch.setattr(cfg_mod, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    cfg_mod.init()
    (tmp_path / "var/run/build-stale.json").write_text(json.dumps({"pid": 999999, "state": "stopped", "exit_code": 0}))

    monkeypatch.setattr(sys, "argv", ["oa", "config", "audit"])
    cli.main()
    audit_out = json.loads(capsys.readouterr().out)
    assert audit_out["ok"] is True

    monkeypatch.setattr(sys, "argv", ["oa", "state", "prune"])
    cli.main()
    prune_out = json.loads(capsys.readouterr().out)
    assert prune_out["files"] == ["build-stale.json"]

    monkeypatch.setattr(sys, "argv", ["oa", "index", "author-works", "status", "--generation", "g_test"])
    cli.main()
    idx_out = json.loads(capsys.readouterr().out)
    assert idx_out["state"] == "absent" and idx_out["ready"] is False
