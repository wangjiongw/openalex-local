"""Unit and API tests for UI branding config, overlay_only queries, and Citation Network subgraphs."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from openalex_api import api, citation_network, config, overlay_store


class FakeCitationBackend:
    """In-memory synthetic ClickHouse + metadata backend for citation network & overlay_only tests."""

    def __init__(self) -> None:
        self.works: dict[str, dict[str, Any]] = {
            "W1": {
                "id": "https://openalex.org/W1",
                "doi": "https://doi.org/10.1000/seminal-1",
                "title": "Foundational Numerical Weather Prediction",
                "publication_year": 2015,
                "type": "article",
                "cited_by_count": 620,
                "open_access": {"is_oa": True},
                "authorships": [{"author": {"display_name": "Alice Lorenz"}}],
                "primary_location": {"source": {"display_name": "Journal of Climate"}},
                "referenced_works": [],
            },
            "W2": {
                "id": "https://openalex.org/W2",
                "doi": "https://doi.org/10.5194/gmd-9-3461-2020",
                "title": "Focal Earth System Data Assimilation",
                "publication_year": 2020,
                "type": "article",
                "cited_by_count": 180,
                "open_access": {"is_oa": True, "oa_url": "https://example.org/w2.pdf"},
                "authorships": [{"author": {"display_name": "Bob Charney"}}],
                "primary_location": {"source": {"display_name": "Geoscientific Model Development"}},
                "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W3", "https://openalex.org/W99"],
            },
            "W3": {
                "id": "https://openalex.org/W3",
                "doi": "https://doi.org/10.1000/prior-3",
                "title": "Satellite Radiance Calibration",
                "publication_year": 2018,
                "type": "article",
                "cited_by_count": 95,
                "open_access": {"is_oa": False},
                "authorships": [{"author": {"display_name": "Carol Rossby"}}],
                "primary_location": {"source": {"display_name": "Remote Sensing"}},
                "referenced_works": ["https://openalex.org/W1"],
            },
            "W4": {
                "id": "https://openalex.org/W4",
                "doi": "https://doi.org/10.1000/citer-4",
                "title": "Global Foundation Model for Medium-Range Forecast",
                "publication_year": 2023,
                "type": "article",
                "cited_by_count": 310,
                "open_access": {"is_oa": True},
                "authorships": [{"author": {"display_name": "David Bjerknes"}}],
                "primary_location": {"source": {"display_name": "Nature"}} ,
                "referenced_works": ["https://openalex.org/W2", "https://openalex.org/W1"],
            },
            "W5": {
                "id": "https://openalex.org/W5",
                "doi": "https://doi.org/10.1000/citer-5",
                "title": "Ensemble Downscaling Benchmark",
                "publication_year": 2025,
                "type": "article",
                "cited_by_count": 25,
                "open_access": {"is_oa": True},
                "authorships": [{"author": {"display_name": "Eve Hadley"}}],
                "primary_location": {"source": {"display_name": "npj Climate"}},
                "referenced_works": ["https://openalex.org/W2", "https://openalex.org/W4"],
            },
        }
        # Directed edges (citing_num, cited_num)
        self.edges: list[tuple[int, int]] = [
            (2, 1),
            (2, 3),
            (2, 99),  # unresolved reference target W99
            (3, 1),   # cross-citation among references: W3 -> W1
            (4, 2),   # incoming citation to focal W2
            (4, 1),   # co-citation cross-edge: W4 -> W1
            (5, 2),   # incoming citation to focal W2
            (5, 4),   # cross-citation among citers: W5 -> W4
        ]
        self.overlay_rows: list[dict[str, Any]] = [
            {
                "work_id": "OVL:doi:10.1000/lithub-delta-2026",
                "source": "crossref_api",
                "publication_year": 2026,
                "updated_seq": 200,
                "updated_at": "2026-12-19T08:00:00Z",
                "raw": json.dumps(
                    {
                        "id": "OVL:doi:10.1000/lithub-delta-2026",
                        "doi": "https://doi.org/10.1000/lithub-delta-2026",
                        "title": "Real-Time Coupled Ocean-Atmosphere Forecast 2026",
                        "publication_year": 2026,
                        "type": "article",
                        "cited_by_count": 4,
                        "open_access": {"is_oa": True},
                        "authorships": [{"author": {"display_name": "Frank Ekman"}}],
                        "referenced_works": ["https://openalex.org/W2", "https://openalex.org/W4"],
                    }
                ),
            }
        ]

    def details(self, generation: str, entity: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        if entity != "works":
            return {}
        return {k: dict(self.works[k]) for k in keys if k in self.works}

    def resolve(self, generation: str, entity: str, scheme: str, token: str) -> list[str]:
        if entity == "works" and scheme == "doi":
            for wid, rec in self.works.items():
                if rec.get("doi", "").lower().endswith(token.lower()):
                    return [wid]
        return []

    def ch(self, sql: str) -> list[dict[str, Any]]:
        import re

        if "references_out" in sql and "uniqExact(cited)" in sql:
            m = re.search(r"citing IN \(([0-9,]+)\)", sql)
            nums = {int(x) for x in m.group(1).split(",")} if m else set()
            return [{"n": len({dst for src, dst in self.edges if src in nums})}]

        if "references_out" in sql and "citing IN" in sql and "cited IN" in sql:
            m1 = re.search(r"citing IN \(([0-9,]+)\)", sql)
            m2 = re.search(r"cited IN \(([0-9,]+)\)", sql)
            s1 = {int(x) for x in m1.group(1).split(",")} if m1 else set()
            s2 = {int(x) for x in m2.group(1).split(",")} if m2 else set()
            return [
                {"citing": src, "cited": dst}
                for src, dst in self.edges
                if src in s1 and dst in s2 and src != dst
            ]

        if "references_out" in sql and "SELECT DISTINCT cited" in sql:
            m = re.search(r"citing IN \(([0-9,]+)\)", sql)
            nums = {int(x) for x in m.group(1).split(",")} if m else set()
            cited = sorted({dst for src, dst in self.edges if src in nums}, reverse=True)
            return [{"cited": dst} for dst in cited]

        if "references_in" in sql and "uniqExact(citing)" in sql:
            m = re.search(r"cited IN \(([0-9,]+)\)", sql)
            nums = {int(x) for x in m.group(1).split(",")} if m else set()
            return [{"n": len({src for src, dst in self.edges if dst in nums})}]

        if "references_in" in sql and "SELECT DISTINCT" in sql:
            m = re.search(r"cited IN \(([0-9,]+)\)", sql)
            nums = {int(x) for x in m.group(1).split(",")} if m else set()
            citing = sorted({src for src, dst in self.edges if dst in nums}, reverse=True)
            return [{"citing": src} for src in citing]

        if "overlay_works" in sql and "SELECT count() n" in sql:
            return [{"n": len(self.overlay_rows)}]

        if "overlay_works" in sql and "SELECT work_id, raw" in sql:
            return [{"work_id": r["work_id"], "raw": r["raw"]} for r in self.overlay_rows]

        if "overlay_works" in sql and "SELECT work_id, source, updated_at" in sql:
            return [
                {"work_id": r["work_id"], "source": r["source"], "updated_at": r["updated_at"]}
                for r in self.overlay_rows
            ]

        if "overlay_id_aliases" in sql:
            return []

        if "overlay_lithub_enrichment" in sql:
            return [
                {
                    "lookup_key": "work:W2",
                    "payload": json.dumps(
                        {
                            "doc_id": "lh_w2",
                            "elh_id": "ELH-00000042",
                            "fulltext_available": True,
                            "figure_count": 5,
                            "figures_bundled": True,
                            "domain_tags": ["大气科学"],
                            "bucket": "2020",
                            "year_release_id": "rel_2020_v1",
                        }
                    ),
                }
            ]

        return []


def test_ui_config_sanitization_and_audit(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENALEX_HOME", str(tmp_path))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config.init()

    default_ui = config.ui_config()
    assert default_ui == {
        "brand_emblem": "OA",
        "brand_title": "OpenAlex Local",
        "brand_subtitle": "本地文献检索与引文工作台",
        "public_lithub_url": "",
        "public_lithub_label": "关联文献馆藏",
    }

    custom = config.ui_config(
        {
            "ui": {
                "brand_emblem": "LAT",
                "brand_title": "Earth LitAtlas",
                "brand_subtitle": "文献检索与引文中台",
                "public_lithub_url": "http://user:secret@companion.example:8090/portal/?token=abc#frag",
                "public_lithub_label": "EarthLitHub 文献馆藏",
            }
        }
    )
    assert custom["brand_title"] == "Earth LitAtlas"
    assert custom["public_lithub_label"] == "EarthLitHub 文献馆藏"
    # Credentials, query parameters, and fragments must be stripped
    assert custom["public_lithub_url"] == "http://companion.example:8090/portal"

    # Reject non-HTTP schemes such as javascript:
    bad_scheme = config.ui_config({"ui": {"public_lithub_url": "javascript:alert(1)"}})
    assert bad_scheme["public_lithub_url"] == ""
    audit = config.audit_config(
        config.config() | {"ui": {"public_lithub_url": "javascript:alert(1)"}}
    )
    assert not audit["ok"]
    assert any("ui.public_lithub_url" in e for e in audit["errors"])


def test_citation_network_subgraph_and_cross_edges(monkeypatch):
    fake_b = FakeCitationBackend()
    meta = {"generation": "gen_test", "complete": True}
    monkeypatch.setattr(overlay_store, "overlay_ready", lambda: True)
    monkeypatch.setattr(
        overlay_store,
        "overlay_state",
        lambda: {
            "ready": True,
            "database": "oa_overlay",
            "works_count": 1,
            "enrichment_count": 1,
            "overlay_generation": "ovl_1",
        },
    )
    monkeypatch.setattr("openalex_api.versions_reader.status", lambda: {"ready": False})

    def _fetch_details(b, g, keys, include_overlay=True):
        out = b.details(g, "works", [k for k in keys if not k.startswith("OVL:")])
        if include_overlay:
            for r in b.overlay_rows:
                if r["work_id"] in keys:
                    out[r["work_id"]] = json.loads(r["raw"])
        return out

    graph = citation_network.build_citation_network(
        fake_b,
        meta,
        "W2",
        fetch_details_fn=_fetch_details,
        scope="record",
        max_references=10,
        max_citations=10,
        sort="impact",
        include_overlay=True,
        include_lithub=True,
    )

    assert graph["meta"]["focal_id"] == "W2"
    assert graph["meta"]["total_references"] == 3
    assert graph["meta"]["returned_references"] == 3
    assert graph["meta"]["unresolved_references"] == 1
    assert graph["meta"]["total_citations"] == 2
    assert graph["meta"]["returned_citations"] == 2
    # Internal cross-edges: W3->W1, W4->W1, W5->W4
    assert graph["meta"]["cross_edges_count"] == 3

    by_id = {n["id"]: n for n in graph["nodes"]}
    assert by_id["W2"]["role"] == "focal"
    assert by_id["W2"]["lithub_enrichment"]["elh_id"] == "ELH-00000042"
    assert by_id["W1"]["role"] == "reference"
    # W1 is cited by W2, W3, and W4 inside the subgraph -> in_degree == 3!
    assert by_id["W1"]["subgraph_in_degree"] == 3
    assert by_id["W99"]["resolved"] is False
    assert by_id["W4"]["role"] == "citation"

    cross_pairs = {(e["source"], e["target"]) for e in graph["edges"] if e["kind"] == "cross_citation"}
    assert cross_pairs == {("W3", "W1"), ("W4", "W1"), ("W5", "W4")}

    # Pure Overlay record OVL:doi:... also builds outgoing citation network from referenced_works
    ovl_graph = citation_network.build_citation_network(
        fake_b,
        meta,
        "OVL:doi:10.1000/lithub-delta-2026",
        fetch_details_fn=_fetch_details,
    )
    assert ovl_graph["meta"]["focal_id"] == "OVL:doi:10.1000/lithub-delta-2026"
    assert ovl_graph["meta"]["returned_references"] == 2
    # Cross-edge W4 -> W2 between its two referenced works is detected!
    assert any(
        e["source"] == "W4" and e["target"] == "W2" and e["kind"] == "cross_citation"
        for e in ovl_graph["edges"]
    )


def test_api_citation_network_and_overlay_only_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENALEX_HOME", str(tmp_path))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config.init()
    raw_cfg = json.loads((tmp_path / "config/local.json").read_text())
    raw_cfg["auth_required"] = False
    raw_cfg["ui"] = {"public_lithub_url": "http://127.0.0.1:8090"}
    config.atomic_json(tmp_path / "config/local.json", raw_cfg)

    fake_b = FakeCitationBackend()
    fake_meta = {
        "generation": "gen_test",
        "complete": True,
        "mode": "full",
        "manifest_sha256": "0" * 64,
        "expected": {"works": {"records": 5}},
    }
    monkeypatch.setattr(api, "backend", lambda: fake_b)
    monkeypatch.setattr(api, "generation", lambda: fake_meta)
    monkeypatch.setattr(
        api,
        "_fetch_work_details",
        lambda b, g, keys, include_overlay=True: {
            **b.details(g, "works", [k for k in keys if not k.startswith("OVL:")]),
            **(
                {r["work_id"]: json.loads(r["raw"]) for r in b.overlay_rows if r["work_id"] in keys}
                if include_overlay
                else {}
            ),
        },
    )
    monkeypatch.setattr(overlay_store, "overlay_ready", lambda: True)
    monkeypatch.setattr(
        overlay_store,
        "overlay_state",
        lambda: {
            "ready": True,
            "database": "oa_overlay",
            "works_count": 1,
            "enrichment_count": 1,
            "overlay_generation": "ovl_1",
        },
    )
    monkeypatch.setattr("openalex_api.versions_reader.status", lambda: {"ready": False})

    client = TestClient(api.app)

    # 1. Citation network HTTP endpoint (both W-ID and slash-containing OVL:doi:...)
    res = client.get("/v1/works/W2/citation-network?max_references=5&max_citations=5")
    assert res.status_code == 200
    body = res.json()
    assert body["meta"]["focal_id"] == "W2"
    assert body["meta"]["cross_edges_count"] == 3

    res_ovl = client.get("/v1/works/OVL:doi:10.1000/lithub-delta-2026/citation-network")
    assert res_ovl.status_code == 200
    assert res_ovl.json()["meta"]["focal_id"] == "OVL:doi:10.1000/lithub-delta-2026"

    # 2. overlay_only=true chronological browse on /v1/works and /works
    ovl_list = client.get("/v1/works?overlay_only=true&include_lithub=true")
    assert ovl_list.status_code == 200
    ovl_data = ovl_list.json()
    assert ovl_data["meta"]["count"] == 1
    assert ovl_data["meta"]["overlay"]["overlay_only"] is True
    assert ovl_data["results"][0]["id"] == "OVL:doi:10.1000/lithub-delta-2026"

    off_ovl = client.get("/works?overlay_only=true")
    assert off_ovl.status_code == 200
    assert off_ovl.json()["meta"]["count"] == 1
    assert off_ovl.json()["meta"]["overlay"]["overlay_only"] is True

    # 3. Conflict validation: /v1/* returns 422 on ValueError; official /works returns 400
    conflict = client.get("/v1/works?overlay_only=true&include_overlay=false")
    assert conflict.status_code == 422

    off_conflict = client.get("/works?overlay_only=true&include_overlay=false")
    assert off_conflict.status_code == 400

    non_works = client.get("/v1/authors?overlay_only=true")
    assert non_works.status_code == 422
