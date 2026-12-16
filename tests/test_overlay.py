"""Isolated regression tests for permanent incremental Overlay (v0.9.0)."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import orjson
import pytest
from fastapi.testclient import TestClient

from openalex_api import (
    api,
    config as config_mod,
    hot_cache,
    manticore_api,
    overlay_store,
    overlay_worker,
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_sql_in_list(sql: str, pattern: str) -> list[str]:
    m = re.search(pattern, sql)
    if not m:
        return []
    inner = m.group(1).strip()
    if not inner:
        return []
    out = []
    for tok in inner.split(","):
        tok = tok.strip()
        if tok.startswith("'") and tok.endswith("'"):
            out.append(tok[1:-1].replace("\\'", "'").replace("\\\\", "\\"))
        else:
            out.append(tok)
    return out


class FakeOverlayBackend:
    """In-memory ClickHouse emulator supporting frozen base + oa_overlay ReplacingMergeTree tables."""

    def __init__(self, base_generation: str = "test_gen"):
        self.base_generation = base_generation
        self.base_works: dict[str, dict[str, Any]] = {}
        self.base_identifiers: dict[tuple[str, str], list[str]] = {}
        self.created_dbs: set[str] = set()
        self.created_tables: set[str] = set()
        self.optimized_tables: list[str] = []

        # oa_overlay tables (ReplacingMergeTree keyed by ORDER BY key)
        self.overlay_works: dict[str, dict[str, Any]] = {}
        self.overlay_identifiers: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.overlay_id_aliases: dict[str, dict[str, Any]] = {}
        self.overlay_lithub_enrichment: dict[str, dict[str, Any]] = {}
        self.overlay_suppressed_base_ids: dict[int, dict[str, Any]] = {}
        self.overlay_batches: list[dict[str, Any]] = []
        self.overlay_watermarks: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        return None

    def details(self, g: str, e: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        if e != "works":
            return {}
        return {k: dict(self.base_works[k]) for k in keys if k in self.base_works}

    def resolve(self, g: str, e: str, scheme: str, value: str) -> list[str]:
        if e != "works":
            return []
        return list(self.base_identifiers.get((scheme, value), []))

    def resolve_many(self, g: str, e: str, scheme: str, values: list[str]) -> dict[str, list[str]]:
        if e != "works":
            return {}
        return {
            v: list(self.base_identifiers[(scheme, v)])
            for v in values
            if (scheme, v) in self.base_identifiers
        }

    def ch(self, query: str, data: bytes | None = None, query_id: str | None = None) -> Any:
        q = " ".join(query.strip().split())
        if q.startswith("CREATE DATABASE"):
            db = q.split()[-1]
            self.created_dbs.add(db)
            return ""
        if q.startswith("CREATE TABLE"):
            m = re.search(r"CREATE TABLE IF NOT EXISTS (\S+)", q)
            if m:
                self.created_tables.add(m.group(1))
            return ""
        if q.startswith("OPTIMIZE TABLE"):
            m = re.search(r"OPTIMIZE TABLE (\S+)", q)
            if m:
                self.optimized_tables.append(m.group(1))
            return ""
        if q.startswith("INSERT INTO"):
            m = re.search(r"INSERT INTO ([^.\s]+)\.(\S+) FORMAT JSONEachRow", q)
            assert m, f"Unexpected INSERT: {q}"
            table = m.group(2)
            rows = [orjson.loads(line) for line in (data or b"").splitlines() if line.strip()]
            for row in rows:
                if table == "overlay_works":
                    key = row["work_id"]
                    prev = self.overlay_works.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_works[key] = row
                elif table == "overlay_identifiers":
                    key = (row["scheme"], row["value"], row["work_id"])
                    prev = self.overlay_identifiers.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_identifiers[key] = row
                elif table == "overlay_id_aliases":
                    key = row["old_id"]
                    prev = self.overlay_id_aliases.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_id_aliases[key] = row
                elif table == "overlay_lithub_enrichment":
                    key = row["lookup_key"]
                    prev = self.overlay_lithub_enrichment.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_lithub_enrichment[key] = row
                elif table == "overlay_suppressed_base_ids":
                    key = int(row["base_numeric_id"])
                    prev = self.overlay_suppressed_base_ids.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_suppressed_base_ids[key] = row
                elif table == "overlay_batches":
                    self.overlay_batches.append(row)
                elif table == "overlay_watermarks":
                    key = row["source"]
                    prev = self.overlay_watermarks.get(key)
                    if prev is None or int(row["updated_seq"]) >= int(prev["updated_seq"]):
                        self.overlay_watermarks[key] = row
            return ""

        # SELECT queries
        if ".entities " in q and "entity='works'" in q:
            wanted = _parse_sql_in_list(q, r"id IN \(([^)]*)\)")
            return [{"id": k} for k in wanted if k in self.base_works]

        if ".overlay_works " in q:
            if "SELECT count() n" in q:
                return [{"n": sum(1 for r in self.overlay_works.values() if int(r["deleted"]) == 0)}]
            if "manticore_docid IN (" in q:
                nums = {int(x) for x in _parse_sql_in_list(q, r"manticore_docid IN \(([^)]*)\)")}
                return [
                    {"manticore_docid": str(r["manticore_docid"]), "work_id": r["work_id"], "raw": r["raw"]}
                    for r in self.overlay_works.values()
                    if int(r["deleted"]) == 0 and int(r["manticore_docid"]) in nums
                ]
            if "work_id IN (" in q:
                wids = set(_parse_sql_in_list(q, r"work_id IN \(([^)]*)\)"))
                return [
                    dict(r, manticore_docid=str(r["manticore_docid"]))
                    for r in self.overlay_works.values()
                    if int(r["deleted"]) == 0 and r["work_id"] in wids
                ]

        if ".overlay_identifiers " in q:
            if "work_id IN (" in q:
                wids = set(_parse_sql_in_list(q, r"work_id IN \(([^)]*)\)"))
                return [
                    {"scheme": r["scheme"], "value": r["value"], "work_id": r["work_id"]}
                    for r in self.overlay_identifiers.values()
                    if int(r["deleted"]) == 0 and r["work_id"] in wids
                ]
            m_sch = re.search(r"scheme='([^']+)'", q)
            sch = m_sch.group(1) if m_sch else ""
            vals = set(_parse_sql_in_list(q, r"value IN \(([^)]*)\)"))
            rows = [
                {"value": r["value"], "work_id": r["work_id"]}
                for r in self.overlay_identifiers.values()
                if int(r["deleted"]) == 0 and r["scheme"] == sch and r["value"] in vals
            ]
            rows.sort(key=lambda r: (r["value"], r["work_id"]))
            return rows

        if ".overlay_id_aliases " in q:
            if "SELECT count() n" in q:
                return [{"n": len(self.overlay_id_aliases)}]
            olds = set(_parse_sql_in_list(q, r"old_id IN \(([^)]*)\)"))
            return [
                {"old_id": r["old_id"], "target_id": r["target_id"]}
                for r in self.overlay_id_aliases.values()
                if r["old_id"] in olds
            ]

        if ".overlay_lithub_enrichment " in q:
            if "uniqExact(doc_id)" in q:
                return [{"n": len({r["doc_id"] for r in self.overlay_lithub_enrichment.values() if r["doc_id"]})}]
            if "SELECT count() n" in q:
                return [{"n": len(self.overlay_lithub_enrichment)}]
            lks = set(_parse_sql_in_list(q, r"lookup_key IN \(([^)]*)\)"))
            return [
                {"lookup_key": r["lookup_key"], "payload": r["payload"]}
                for r in self.overlay_lithub_enrichment.values()
                if r["lookup_key"] in lks
            ]

        if ".overlay_suppressed_base_ids " in q:
            if "SELECT count() n" in q:
                return [{"n": len(self.overlay_suppressed_base_ids)}]
            return [
                {"base_numeric_id": str(n)}
                for n in sorted(self.overlay_suppressed_base_ids)
            ]

        if ".overlay_watermarks " in q:
            m_src = re.search(r"WHERE source='([^']+)'", q)
            if m_src:
                row = self.overlay_watermarks.get(m_src.group(1))
                return [row] if row else []
            return [self.overlay_watermarks[k] for k in sorted(self.overlay_watermarks)]

        raise AssertionError(f"Unhandled FakeOverlayBackend SQL: {q}")


class FakeManticoreClient:
    """In-memory Manticore emulator supporting RT table creation, bulk replace/delete, and search."""

    def __init__(self):
        self.tables: dict[str, dict[int, dict[str, Any]]] = {}
        self.sql_log: list[str] = []
        self.deleted_log: list[tuple[str, list[int]]] = []
        self.last_search_body: dict[str, Any] | None = None

    def close(self) -> None:
        return None

    def sql(self, query: str) -> list[dict[str, Any]]:
        self.sql_log.append(query)
        q = query.strip()
        if q.upper() == "SHOW TABLES":
            return [{"data": [{"Table": name, "Type": "rt"} for name in sorted(self.tables)]}]
        m = re.match(r"CREATE TABLE ([a-z][a-z0-9_]*)\b", q, re.I)
        if m:
            self.tables.setdefault(m.group(1), {})
            return [{"total": 0, "error": "", "warning": ""}]
        return [{"total": 0, "error": "", "warning": ""}]

    def rows(self, query: str) -> list[dict[str, Any]]:
        return self.sql(query)[0].get("data", [])

    def bulk(self, table: str, documents: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
        tbl = self.tables.setdefault(table, {})
        for docid, doc in documents:
            tbl[int(docid)] = doc
        return {"errors": False}

    def delete_ids(self, table: str, doc_ids: list[int]) -> dict[str, Any]:
        tbl = self.tables.setdefault(table, {})
        self.deleted_log.append((table, list(doc_ids)))
        for docid in doc_ids:
            tbl.pop(int(docid), None)
        return {"errors": False}

    def search(self, body: dict[str, Any]) -> dict[str, Any]:
        self.last_search_body = body
        table_names = [t.strip() for t in body["table"].split(",") if t.strip()]
        suppressed: set[int] = set()
        required_id: int | None = None

        def _scan(node: Any) -> None:
            nonlocal required_id
            if not isinstance(node, dict):
                return
            if "equals" in node and set(node["equals"]) == {"id"}:
                required_id = int(node["equals"]["id"])
            if "bool" in node:
                spec = node["bool"]
                for child in spec.get("must_not") or []:
                    if isinstance(child, dict) and "in" in child and set(child["in"]) == {"id"}:
                        suppressed.update(int(x) for x in child["in"]["id"])
                for k in ("must", "filter", "should"):
                    kids = spec.get(k) or []
                    for c in (kids if isinstance(kids, list) else [kids]):
                        _scan(c)

        _scan(body.get("query") or {})

        hits = []
        for tname in table_names:
            for docid, doc in sorted(self.tables.get(tname, {}).items()):
                if docid in suppressed:
                    continue
                if required_id is not None and docid != required_id:
                    continue
                hits.append(
                    {
                        "_id": docid,
                        "_score": 10,
                        "_source": {
                            "original_id": doc["original_id"],
                            "group_name": doc.get("group_name", ""),
                        },
                    }
                )
        limit = int(body.get("limit", 25))
        offset = int(body.get("offset", 0))
        page_hits = hits[offset : offset + limit]
        return {
            "hits": {
                "total": len(hits),
                "total_relation": "eq",
                "hits": page_hits,
            },
            "scroll": "fake-scroll-token" if offset + len(page_hits) < len(hits) else None,
        }


def _setup_workspace(tmp_path: Path, monkeypatch, *, auth_required: bool = False, overlay_cfg: dict | None = None):
    monkeypatch.setattr(config_mod, "ROOT", tmp_path)
    monkeypatch.setattr(api, "ROOT", tmp_path)
    config_mod.clear_config_cache()
    hot_cache.clear()
    config_mod.init()
    cfg_path = tmp_path / "config/local.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["auth_required"] = auth_required
    cfg["api_keys"] = ["read-key-1"]
    cfg["hot_cache_entries"] = 0
    cfg["hot_cache_meta_entries"] = 0
    cfg["manifest_cache_ttl"] = 0.0
    if overlay_cfg is not None:
        cfg["overlay"] = overlay_cfg
    config_mod.atomic_json(cfg_path, cfg)

    # Publish a minimal frozen generation + sealed native_v2 Manticore search build
    gen = "test_gen"
    gdir = tmp_path / "var/generations" / gen
    gdir.mkdir(parents=True, exist_ok=True)
    bdir = gdir / "searches/b1"
    bdir.mkdir(parents=True, exist_ok=True)
    config_mod.atomic_json(
        gdir / "generation.json",
        {
            "generation": gen,
            "mode": "pilot",
            "validated": True,
            "complete": True,
            "metadata_frozen": True,
            "manifest_sha256": "0" * 64,
            "expected": {"works": {"records": 2}},
        },
    )
    from openalex_api.manticore_build import signature as mc_sig
    config_mod.atomic_json(
        bdir / "build.json",
        {
            "build": "b1",
            "generation": gen,
            "engine": "manticore",
            "engine_version": "29.9.0",
            "physical_layout": "native_v2",
            "projection_signature": mc_sig("native_v2"),
            "state": "validated",
            "collection": "earth_scope_v1",
            "collection_signature": "sig1",
            "expected_groups": {"core": 2},
            "earth_expected": 2,
            "earth_complete": True,
            "ready_scopes": ["available", "earth_sciences"],
            "indexes": {"works": "oa_mc_base"},
            "entities": {"works": {"count": 2}},
            "segments": [
                {"entity": "works", "index": "oa_mc_base", "count": 2, "sealed": True}
            ],
        },
    )
    config_mod.atomic_json(gdir / "search-active.json", {"build": "b1"})
    config_mod.atomic_json(tmp_path / "var/active.json", {"generation": gen})
    return cfg


def _write_handoff_manifest(batch_dir: Path, source: str, records: list[dict[str, Any]], *, gz: bool = True) -> tuple[Path, str]:
    batch_dir.mkdir(parents=True, exist_ok=True)
    rec_name = "records.jsonl.gz" if gz else "records.jsonl"
    rec_path = batch_dir / rec_name
    if gz:
        with gzip.open(rec_path, "wt", encoding="utf-8") as fp:
            for r in records:
                fp.write(json.dumps(r, ensure_ascii=False) + "\n")
    else:
        with rec_path.open("wt", encoding="utf-8") as fp:
            for r in records:
                fp.write(json.dumps(r, ensure_ascii=False) + "\n")
    manifest = {
        "schema_version": "lithub.meta_delta.v1",
        "source": source,
        "scope_key": "test",
        "batch_id": batch_dir.name,
        "record_count": len(records),
        "records_file": rec_name,
        "records_sha256": _sha256_file(rec_path),
    }
    mp = batch_dir / "HANDOFF_MANIFEST.json"
    mp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return mp, _sha256_file(mp)


# ---------------------------------------------------------------------------
# 1. Fail-Closed X-Ingest-Key Auth (Independent of auth_required)
# ---------------------------------------------------------------------------

def test_fail_closed_ingest_auth_even_when_read_auth_disabled(tmp_path, monkeypatch):
    # Case A: overlay disabled, read auth disabled -> write routes MUST return 503
    _setup_workspace(tmp_path, monkeypatch, auth_required=False, overlay_cfg={"enabled": False, "ingest_api_keys": []})
    client = TestClient(api.app)
    assert client.get("/v1/overlay/status").status_code == 200
    assert client.post("/v1/overlay/records", json={"records": [{"doi": "10.1000/a"}]}).status_code == 503
    assert client.post("/v1/overlay/batches", json={"mode": "handoff_manifest", "manifest_path": "/tmp/x"}).status_code == 503
    assert client.post("/v1/overlay/compact", json={}).status_code == 503

    # Case B: overlay enabled but empty ingest_api_keys -> STILL fail-closed 503
    _setup_workspace(tmp_path, monkeypatch, auth_required=False, overlay_cfg={"enabled": True, "ingest_api_keys": []})
    assert client.post("/v1/overlay/records", json={"records": [{"doi": "10.1000/a"}]}).status_code == 503

    # Case C: overlay enabled with ingest key, read auth_required=False -> missing/wrong key returns 401
    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={"enabled": True, "ingest_api_keys": ["super-ingest-secret"]},
    )
    assert client.post("/v1/overlay/records", json={"records": [{"doi": "10.1000/a"}]}).status_code == 401
    assert (
        client.post(
            "/v1/overlay/records",
            headers={"X-Ingest-Key": "wrong-key"},
            json={"records": [{"doi": "10.1000/a"}]},
        ).status_code
        == 401
    )
    ok = client.post(
        "/v1/overlay/records",
        headers={"X-Ingest-Key": "super-ingest-secret"},
        json={"records": [{"doi": "10.1000/a", "title": "Auth Ok"}]},
    )
    assert ok.status_code == 202
    job_id = ok.json()["job_id"]
    assert client.get(f"/v1/overlay/batches/{job_id}").status_code == 401
    assert client.get(f"/v1/overlay/batches/{job_id}", headers={"X-Ingest-Key": "super-ingest-secret"}).status_code == 200

    # Case D: read auth_required=True -> X-Ingest-Key alone works for write routes; /status requires X-API-Key
    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=True,
        overlay_cfg={"enabled": True, "ingest_api_keys": ["super-ingest-secret"]},
    )
    assert client.get("/v1/overlay/status").status_code == 401
    assert client.get("/v1/overlay/status", headers={"X-API-Key": "read-key-1"}).status_code == 200
    ok2 = client.post(
        "/v1/overlay/records",
        headers={"X-Ingest-Key": "super-ingest-secret"},
        json={"records": [{"doi": "10.1000/b", "title": "Write without X-API-Key"}]},
    )
    assert ok2.status_code == 202


# ---------------------------------------------------------------------------
# 2. Allowlist Path Traversal / Symlink Escape & SHA256 Rejection
# ---------------------------------------------------------------------------

def test_handoff_allowlist_and_sha256_validation(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed_handoff"
    outside = tmp_path / "outside_handoff"
    mp_ok, sha_ok = _write_handoff_manifest(allowed / "b1", "crossref_api", [{"doi": "10.1000/ok", "title": "OK"}])
    mp_out, sha_out = _write_handoff_manifest(outside / "b2", "crossref_api", [{"doi": "10.1000/out", "title": "OUT"}])

    # Symlink inside allowed root escaping to outside manifest
    sym = allowed / "escape_manifest.json"
    sym.symlink_to(mp_out)

    # Manifest inside allowed root whose records_file is a symlink escaping outside
    escape_dir = allowed / "b_escape_rec"
    escape_dir.mkdir(parents=True)
    (escape_dir / "records.jsonl.gz").symlink_to(outside / "b2/records.jsonl.gz")
    mp_rec_esc = escape_dir / "HANDOFF_MANIFEST.json"
    mp_rec_esc.write_text(
        json.dumps(
            {
                "source": "crossref_api",
                "records_file": "records.jsonl.gz",
                "records_sha256": _sha256_file(outside / "b2/records.jsonl.gz"),
            }
        ),
        encoding="utf-8",
    )

    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={
            "enabled": True,
            "ingest_api_keys": ["k1"],
            "allowed_handoff_roots": [str(allowed)],
        },
    )
    client = TestClient(api.app)
    hdr = {"X-Ingest-Key": "k1"}

    # Outside root -> 422
    assert (
        client.post(
            "/v1/overlay/batches",
            headers=hdr,
            json={"mode": "handoff_manifest", "manifest_path": str(mp_out), "expected_sha256": sha_out},
        ).status_code
        == 422
    )
    # Relative path -> 422
    assert (
        client.post(
            "/v1/overlay/batches",
            headers=hdr,
            json={"mode": "handoff_manifest", "manifest_path": "allowed_handoff/b1/HANDOFF_MANIFEST.json"},
        ).status_code
        == 422
    )
    # Symlink escape -> 422
    assert (
        client.post(
            "/v1/overlay/batches",
            headers=hdr,
            json={"mode": "handoff_manifest", "manifest_path": str(sym), "expected_sha256": sha_out},
        ).status_code
        == 422
    )
    # Records symlink escape -> 422
    assert (
        client.post(
            "/v1/overlay/batches",
            headers=hdr,
            json={"mode": "handoff_manifest", "manifest_path": str(mp_rec_esc)},
        ).status_code
        == 422
    )
    # SHA256 mismatch -> 422
    assert (
        client.post(
            "/v1/overlay/batches",
            headers=hdr,
            json={"mode": "handoff_manifest", "manifest_path": str(mp_ok), "expected_sha256": "a" * 64},
        ).status_code
        == 422
    )
    # Valid allowlisted manifest -> 202
    r_ok = client.post(
        "/v1/overlay/batches",
        headers=hdr,
        json={
            "mode": "handoff_manifest",
            "batch_kind": "meta_delta",
            "manifest_path": str(mp_ok),
            "expected_sha256": sha_ok,
            "idempotency_key": "idem-allow-1",
        },
    )
    assert r_ok.status_code == 202
    # Idempotency returns same job_id
    r_dup = client.post(
        "/v1/overlay/batches",
        headers=hdr,
        json={
            "mode": "handoff_manifest",
            "batch_kind": "meta_delta",
            "manifest_path": str(mp_ok),
            "expected_sha256": sha_ok,
            "idempotency_key": "idem-allow-1",
        },
    )
    assert r_dup.status_code == 202
    assert r_dup.json()["job_id"] == r_ok.json()["job_id"]
    assert r_dup.json().get("deduplicated") is True


# ---------------------------------------------------------------------------
# 3. Inline 200-Record Limit
# ---------------------------------------------------------------------------

def test_inline_records_limit_and_idempotency(tmp_path, monkeypatch):
    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={"enabled": True, "ingest_api_keys": ["k1"]},
    )
    client = TestClient(api.app)
    hdr = {"X-Ingest-Key": "k1"}
    too_many = [{"doi": f"10.1000/r{i}", "title": f"T{i}"} for i in range(201)]
    assert client.post("/v1/overlay/records", headers=hdr, json={"records": too_many}).status_code == 422
    assert client.post("/v1/overlay/records", headers=hdr, json={"records": []}).status_code == 422

    r1 = client.post(
        "/v1/overlay/records",
        headers=hdr,
        json={"idempotency_key": "rec-idem-1", "records": [{"doi": "10.1000/ok1", "title": "R1"}]},
    )
    r2 = client.post(
        "/v1/overlay/records",
        headers=hdr,
        json={"idempotency_key": "rec-idem-1", "records": [{"doi": "10.1000/ok1", "title": "R1"}]},
    )
    assert r1.status_code == 202 and r2.status_code == 202
    assert r1.json()["job_id"] == r2.json()["job_id"]


# ---------------------------------------------------------------------------
# 4. 5-Source Normalization + native_v2 Projection Compatibility
# ---------------------------------------------------------------------------

def test_normalize_five_lithub_sources_and_native_v2_projection():
    samples = [
        (
            "openalex_api",
            {
                "id": "oa:W200225027",
                "openalex_id": "W200225027",
                "doi": "10.6036/dynaii",
                "title": "DYNA Environmental Study",
                "abstract": "Environmental assessment of landfills.",
                "authors": [{"name": "Jane Doe", "orcid": "https://orcid.org/0000-0001-8110-7819"}],
                "pub_year": 2026,
                "pub_date": "2026-12-09",
                "source_id": "S135704260",
                "venue": "DYNA",
                "primary_topic": {"id": "https://openalex.org/T12227", "display_name": "EIA", "field_id": "23", "subfield_id": "2308"},
                "is_oa": True,
                "cited_by_count": 9,
                "raw_source": "openalex_api",
            },
            "W200225027",
        ),
        (
            "crossref_api",
            {
                "doi": "10.1002/qj.70308",
                "title": "Extreme precipitation in Western Himalayas",
                "abstract": "Extreme precipitation events study.",
                "authors": [{"name": "Priya Bharati", "orcid": "https://orcid.org/0009-0003-8223-9399"}],
                "pub_year": 2026,
                "pub_date": "2026-09-17",
                "venue": "QJRMS",
                "type": "journal-article",
                "oa_pdf_url": "https://example.org/qj.pdf",
                "raw_source": "crossref_api",
            },
            "OVL:doi:10.1002/qj.70308",
        ),
        (
            "eartharxiv_osf",
            {
                "doi": "10.31223/osf.io/2p9wg",
                "title": "Projected Rainfall over Brazil",
                "abstract": "Regional climate model study.",
                "pub_year": 2026,
                "pub_date": "2026-10-01",
                "venue": "EarthArXiv",
                "type": "posted-content",
                "tags": ["climate models", "bias correction"],
                "raw_source": "eartharxiv_osf",
            },
            "OVL:doi:10.31223/osf.io/2p9wg",
        ),
        (
            "hf_daily_papers",
            {
                "arxiv_id": "2612.15111",
                "title": "AGX Cave Physics Learning",
                "abstract": "Physics-based robot learning.",
                "authors": [{"name": "Karam Daaboul", "orcid": None}],
                "pub_year": 2026,
                "pub_date": "2026-12-09",
                "domain_tags": ["ai_cs"],
                "raw_source": "hf_daily_papers",
            },
            "OVL:arxiv:2612.15111",
        ),
        (
            "arxiv_oai",
            {
                "arxiv_id": "2611.04027v2",
                "title": "Neural Weather Assimilation",
                "abstract": "Data assimilation with transformers.",
                "authors": [{"name": "Alice Zhang", "orcid": None}],
                "categories": ["physics.ao-ph", "cs.LG"],
                "pub_year": 2026,
                "raw_source": "arxiv_oai",
            },
            "OVL:arxiv:2611.04027",
        ),
    ]

    for src, rec, expected_id in samples:
        norm = overlay_store.normalize_incoming_record(rec, default_source=src)
        assert norm is not None
        assert norm["work_id"] == expected_id
        assert overlay_store.is_overlay_docid(norm["manticore_docid"])
        assert norm["manticore_docid"] < 2**63
        # Ensure native_v2 projection succeeds without mutating manticore_engine/manticore_formats
        docid, mc_doc = overlay_store.project_overlay_for_manticore(
            norm["work_id"], norm["manticore_docid"], norm["raw"], layout="native_v2", source=src
        )
        assert docid == norm["manticore_docid"]
        assert mc_doc["original_id"] == expected_id
        assert mc_doc["attrs"]["id"] == expected_id

    # Invalid record with neither W, DOI, nor arXiv ID returns None
    assert overlay_store.normalize_incoming_record({"title": "No ID at all"}) is None


# ---------------------------------------------------------------------------
# 5–9. End-to-End Promotion, Unified Search, Suppression, Enrichment, ArXiv Fallback & Compaction
# ---------------------------------------------------------------------------

def test_full_overlay_lifecycle_promotion_search_enrichment_and_compaction(tmp_path, monkeypatch):
    handoff_dir = tmp_path / "handoff"
    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={
            "enabled": True,
            "ingest_api_keys": ["ingest-secret"],
            "allowed_handoff_roots": [str(handoff_dir)],
        },
    )

    fake_b = FakeOverlayBackend(base_generation="test_gen")
    fake_mc = FakeManticoreClient()

    # Seed frozen base with W100 (will be updated by overlay) and W200 (untouched base record)
    w100_base = {
        "id": "https://openalex.org/W100",
        "doi": "https://doi.org/10.1000/base100",
        "title": "Old Climate Baseline Title",
        "display_name": "Old Climate Baseline Title",
        "publication_year": 2024,
        "type": "article",
        "cited_by_count": 5,
        "abstract_inverted_index": {"Old": [0], "climate": [1], "baseline": [2]},
        "authorships": [],
    }
    w200_base = {
        "id": "https://openalex.org/W200",
        "doi": "https://doi.org/10.1000/base200",
        "title": "Frozen Climate Record W200",
        "display_name": "Frozen Climate Record W200",
        "publication_year": 2023,
        "type": "article",
        "cited_by_count": 12,
        "abstract_inverted_index": {"Frozen": [0], "climate": [1]},
        "authorships": [],
    }
    fake_b.base_works["W100"] = w100_base
    fake_b.base_works["W200"] = w200_base
    fake_b.base_identifiers[("doi", "10.1000/base100")] = ["W100"]
    fake_b.base_identifiers[("doi", "10.1000/base200")] = ["W200"]

    # Seed frozen base Manticore segment oa_mc_base
    fake_mc.bulk(
        "oa_mc_base",
        [
            (100, {"original_id": "W100", "group_name": "core"}),
            (200, {"original_id": "W200", "group_name": "core"}),
        ],
    )

    monkeypatch.setattr(api, "backend", lambda: fake_b)
    monkeypatch.setattr(manticore_api, "client", lambda: fake_mc)

    client = TestClient(api.app)
    hdr = {"X-Ingest-Key": "ingest-secret"}

    # Step 1: Ingest Crossref + HF Daily Papers batch (no OpenAlex W IDs yet -> OVL:doi & OVL:arxiv)
    mp1, sha1 = _write_handoff_manifest(
        handoff_dir / "crossref_api/b1",
        "crossref_api",
        [
            {
                "doi": "10.1002/qj.70308",
                "title": "Himalayan Extreme Climate Precipitation",
                "abstract": "Rich crossref abstract preserved on promotion.",
                "pub_year": 2026,
                "pub_date": "2026-11-20",
                "raw_source": "crossref_api",
            },
            {
                "arxiv_id": "2612.04027",
                "title": "Foundation Weather Model Climate AI",
                "abstract": "Preprint climate AI paper.",
                "pub_year": 2026,
                "pub_date": "2026-12-10",
                "raw_source": "hf_daily_papers",
            },
            {"title": "Missing all identifiers"},
        ],
    )
    r_b1 = client.post(
        "/v1/overlay/batches",
        headers=hdr,
        json={
            "mode": "handoff_manifest",
            "batch_kind": "meta_delta",
            "source": "crossref_api",
            "manifest_path": str(mp1),
            "expected_sha256": sha1,
            "idempotency_key": "batch-1",
        },
    )
    assert r_b1.status_code == 202
    st1 = overlay_worker.process_job(r_b1.json()["job_id"], backend=fake_b, mc_client=fake_mc, use_manticore=True)
    assert st1["status"] == "committed"
    assert st1["inserted"] == 2
    assert st1["skipped_invalid"] == 1

    ovl_doi_id = "OVL:doi:10.1002/qj.70308"
    ovl_doi_docid = overlay_store.overlay_manticore_docid(ovl_doi_id)
    assert ovl_doi_docid in fake_mc.tables["oa_overlay_works_rt"]

    # Step 2: Ingest OpenAlex batch that (a) promotes OVL:doi:10.1002/qj.70308 -> W900001 and (b) updates base W100
    r_b2 = client.post(
        "/v1/overlay/records",
        headers=hdr,
        json={
            "batch_kind": "meta_delta",
            "source": "openalex_api",
            "idempotency_key": "batch-2",
            "records": [
                {
                    "openalex_id": "W900001",
                    "doi": "10.1002/qj.70308",
                    "title": "Himalayan Extreme Climate Precipitation (Official OA)",
                    "abstract": None,  # missing in OA delta -> must inherit Crossref abstract!
                    "pub_year": 2026,
                    "cited_by_count": 3,
                    "raw_source": "openalex_api",
                },
                {
                    "openalex_id": "W100",
                    "doi": "10.1000/base100",
                    "title": "Updated Climate Title W100",
                    "abstract": "Updated abstract in overlay.",
                    "pub_year": 2024,
                    "cited_by_count": 42,
                    "raw_source": "openalex_api",
                },
            ],
        },
    )
    assert r_b2.status_code == 202
    st2 = overlay_worker.process_job(r_b2.json()["job_id"], backend=fake_b, mc_client=fake_mc, use_manticore=True)
    assert st2["status"] == "committed"
    assert st2["promoted"] == 1
    assert st2["suppressed_base"] == 1
    # Old OVL:doi docid MUST be deleted from Manticore RT table
    assert ovl_doi_docid not in fake_mc.tables["oa_overlay_works_rt"]
    assert any(ovl_doi_docid in ids for _, ids in fake_mc.deleted_log)
    # Alias OVL:doi:10.1002/qj.70308 -> W900001 MUST redirect cleanly and preserve merged abstract
    r_alias = client.get(f"/v1/works/{ovl_doi_id}")
    assert r_alias.status_code == 200
    body_alias = r_alias.json()
    assert body_alias["id"] == "https://openalex.org/W900001"
    assert "Rich" in body_alias["abstract_inverted_index"]
    assert "lithub_enrichment" not in body_alias  # pure OpenAlex JSON by default!

    # Step 3: Ingest lithub_enrichment sidecar for BOTH base W200 and overlay W900001 (zero Manticore writes!)
    mc_count_before = len(fake_mc.tables["oa_overlay_works_rt"])
    r_enr = client.post(
        "/v1/overlay/records",
        headers=hdr,
        json={
            "batch_kind": "lithub_enrichment",
            "source": "lithub_enrichment",
            "idempotency_key": "enr-1",
            "records": [
                {
                    "doc_id": "oa:W200",
                    "openalex_id": "W200",
                    "doi": "10.1000/base200",
                    "domain_tags": ["earth:atmospheric_sciences"],
                    "article_kind": "research_article",
                    "queue_tier": "P0",
                    "taxonomy_version": "esks_v1",
                    "fulltext_available": True,
                    "status": "packed",
                    "has_alphaxiv_overview": False,
                    "has_local_summary": True,
                    "bucket": "2023",
                    "year_release_id": "2023_v1",
                },
                {
                    "doc_id": "arxiv:2612.04027",
                    "arxiv_id": "2612.04027",
                    "domain_tags": ["earth:climate", "ai:foundation_model"],
                    "fulltext_available": True,
                    "has_alphaxiv_overview": True,
                    "bucket": "2026",
                    "year_release_id": "2026_r2",
                },
            ],
        },
    )
    assert r_enr.status_code == 202
    st_enr = overlay_worker.process_job(r_enr.json()["job_id"], backend=fake_b, mc_client=fake_mc, use_manticore=True)
    assert st_enr["status"] == "committed"
    assert st_enr["enrichments_upserted"] == 2
    assert len(fake_mc.tables["oa_overlay_works_rt"]) == mc_count_before  # zero Manticore bloat!

    # Step 4: Unified search merges overlay + suppresses old base W100 (no duplicates!)
    r_search = client.get("/v1/works", params={"search": "climate"})
    assert r_search.status_code == 200
    assert r_search.headers["x-data-source"] == "local-openalex-snapshot+overlay"
    sdata = r_search.json()
    ids_returned = [r["id"] for r in sdata["results"]]
    assert len(ids_returned) == len(set(ids_returned)) == 4
    assert "https://openalex.org/W100" in ids_returned
    assert "https://openalex.org/W200" in ids_returned
    assert "https://openalex.org/W900001" in ids_returned
    assert "OVL:arxiv:2612.04027" in ids_returned
    w100_hit = next(r for r in sdata["results"] if r["id"] == "https://openalex.org/W100")
    assert w100_hit["title"] == "Updated Climate Title W100"  # Overlay version wins!
    assert "lithub_enrichment" not in w100_hit  # Default JSON stays 100% pure!
    assert sdata["meta"]["overlay"]["included"] is True

    # Step 5: Exact ID filter for suppressed base W100 rewrites to Overlay docid
    r_w100_filter = client.get("/v1/works", params={"filter": "id:W100"})
    assert r_w100_filter.status_code == 200
    assert len(r_w100_filter.json()["results"]) == 1
    assert r_w100_filter.json()["results"][0]["title"] == "Updated Climate Title W100"

    # Step 6: Opt-out include_overlay=false reverts strictly to frozen base
    r_base_only = client.get("/v1/works", params={"search": "climate", "include_overlay": "false"})
    assert r_base_only.status_code == 200
    assert r_base_only.headers["x-data-source"] == "local-openalex-snapshot"
    bdata = r_base_only.json()
    assert [r["id"] for r in bdata["results"]] == ["https://openalex.org/W100", "https://openalex.org/W200"]
    assert bdata["results"][0]["title"] == "Old Climate Baseline Title"
    assert bdata["meta"]["overlay"] == {"included": False}

    # Cursor fingerprint isolation between include_overlay=true and include_overlay=false
    r_p1 = client.get("/v1/works", params={"search": "climate", "per_page": 2, "cursor": "*"})
    assert r_p1.status_code == 200
    cur = r_p1.json()["meta"]["next_cursor"]
    assert cur
    assert client.get("/v1/works", params={"search": "climate", "per_page": 2, "cursor": cur, "include_overlay": "false"}).status_code == 422

    # Step 7: Virtual field lithub_enrichment via select and include_lithub=true
    r_sel = client.get("/v1/works/W200", params={"select": "id,title,lithub_enrichment"})
    assert r_sel.status_code == 200
    assert r_sel.json()["lithub_enrichment"]["domain_tags"] == ["earth:atmospheric_sciences"]
    assert r_sel.json()["lithub_enrichment"]["fulltext_available"] is True

    r_inc = client.get("/v1/works", params={"search": "climate", "include_lithub": "true"})
    assert r_inc.status_code == 200
    arxiv_card = next(r for r in r_inc.json()["results"] if r["id"] == "OVL:arxiv:2612.04027")
    assert arxiv_card["lithub_enrichment"]["has_alphaxiv_overview"] is True
    assert arxiv_card["lithub_enrichment"]["in_overlay"] is True

    # Step 8: scheme=arxiv lookup, /v1/arxiv/lookup overlay fallback, and /v1/works/batch
    r_arx_w = client.get("/v1/works/lookup", params={"scheme": "arxiv", "identifier": "2612.04027", "include_lithub": "true"})
    assert r_arx_w.status_code == 200
    assert r_arx_w.json()["id"] == "OVL:arxiv:2612.04027"
    assert r_arx_w.json()["lithub_enrichment"]["bucket"] == "2026"

    r_arx_fb = client.get("/v1/arxiv/lookup", params={"identifier": "2612.04027"})
    assert r_arx_fb.status_code == 200
    assert r_arx_fb.json()["overlay_fallback"] is True
    assert r_arx_fb.json()["work_id"] == "OVL:arxiv:2612.04027"

    r_batch = client.post(
        "/v1/works/batch",
        params={"select": "id,title,lithub_enrichment"},
        json={"identifiers": ["W200", ovl_doi_id, "arxiv:2612.04027"]},
    )
    assert r_batch.status_code == 200
    statuses = [item["status"] for item in r_batch.json()["results"]]
    assert statuses == ["found", "found", "found"]
    assert r_batch.json()["results"][1]["results"][0]["id"] == "https://openalex.org/W900001"

    # Official /works?filter=doi:... merges overlay new DOI
    r_off_doi = client.get("/works", params={"filter": "doi:10.1002/qj.70308"})
    assert r_off_doi.status_code == 200
    assert r_off_doi.json()["meta"]["count"] == 1
    assert r_off_doi.json()["results"][0]["id"] == "https://openalex.org/W900001"

    # Capabilities and /v1/overlay/status surface overlay state and lithub_enrichment
    caps = client.get("/capabilities").json()
    assert "lithub_enrichment" in caps["work_virtual_select_fields"]
    assert caps["overlay"]["ready"] is True
    assert caps["overlay"]["works_count"] == 3  # W900001, W100, OVL:arxiv:2612.04027
    assert caps["overlay"]["suppressed_base_count"] == 1

    # Step 9: Compaction job runs OPTIMIZE TABLE ... FINAL & Manticore FLUSH/OPTIMIZE
    r_cmp = client.post("/v1/overlay/compact", headers=hdr, json={"reason": "test"})
    assert r_cmp.status_code == 202
    st_cmp = overlay_worker.process_job(r_cmp.json()["job_id"], backend=fake_b, mc_client=fake_mc, use_manticore=True)
    assert st_cmp["status"] == "committed"
    assert st_cmp["manticore_compacted"] is True
    assert "oa_overlay.overlay_works" in fake_b.optimized_tables
    assert any("FLUSH RAMCHUNK oa_overlay_works_rt" in s for s in fake_mc.sql_log)
    assert any("OPTIMIZE TABLE oa_overlay_works_rt" in s for s in fake_mc.sql_log)
    assert client.get("/v1/overlay/status").json()["last_compacted_at"] is not None


def test_overlay_writer_lock_mutual_exclusion(tmp_path, monkeypatch):
    import fcntl
    from openalex_api.ingest import local_lock_path

    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={"enabled": True, "ingest_api_keys": ["k1"]},
    )
    lock_file = local_lock_path(tmp_path / "var/run/overlay-writer.lock")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(RuntimeError, match="Another operation holds"):
                overlay_worker.process_job("0" * 32)
        finally:
            fcntl.flock(holder, fcntl.LOCK_UN)


def test_iter_jsonl_zst_when_zstandard_installed(tmp_path):
    zstd = pytest.importorskip("zstandard")
    p = tmp_path / "records.jsonl.zst"
    raw = b'{"doi":"10.1000/z1","title":"Zstd One"}\n{"arxiv_id":"2612.00001","title":"Zstd Two"}\n'
    cctx = zstd.ZstdCompressor()
    p.write_bytes(cctx.compress(raw))
    rows = list(overlay_worker.iter_jsonl_records(p))
    assert len(rows) == 2
    assert rows[0]["doi"] == "10.1000/z1"
    assert rows[1]["arxiv_id"] == "2612.00001"


def test_get_job_retries_transient_shared_fs_absence(tmp_path, monkeypatch):
    _setup_workspace(
        tmp_path,
        monkeypatch,
        auth_required=False,
        overlay_cfg={"enabled": True, "ingest_api_keys": ["k1"]},
    )
    job = overlay_worker.enqueue_records_batch({"records": [{"doi": "10.1000/dtfs", "title": "DTFS"}]})
    jid = job["job_id"]
    state_p = overlay_worker.job_dir(jid) / "state.json"
    real_read_text = Path.read_text
    calls = {"n": 0}

    def flaky_read_text(self, *args, **kwargs):
        if self == state_p and calls["n"] == 0:
            calls["n"] += 1
            raise FileNotFoundError("transient DTFS replace")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    got = overlay_worker.get_job(jid)
    assert got["job_id"] == jid
    assert calls["n"] == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node runtime not installed")
def test_ui_format_overlay_and_lithub_badges():
    script = """
import * as fmt from './openalex_api/static/ui_format.js';
const fresh = fmt.formatOverlayFreshness({ ready: true, works_count: 150, enrichment_count: 1347, updated_at: '2026-12-16T12:00:00Z' });
const badges = fmt.extractLithubBadges({
  id: 'OVL:arxiv:2612.04027',
  lithub_enrichment: {
    in_overlay: true,
    overlay_source: 'hf_daily_papers',
    fulltext_available: true,
    has_alphaxiv_overview: true,
    domain_tags: ['earth:climate', 'ai:ml'],
    bucket: '2026',
    year_release_id: '2026_r1'
  }
});
console.log(JSON.stringify({ fresh, badges }));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert "150" in out["fresh"] and "2026-12-16" in out["fresh"]
    texts = [b["text"] for b in out["badges"]]
    assert any(t.startswith("Overlay") for t in texts)
    assert "全文就绪" in texts
    assert "alphaXiv 概览" in texts
    assert "earth:climate" in texts
