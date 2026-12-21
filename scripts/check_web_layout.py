#!/usr/bin/env python3
"""Check the packaged OpenAlex Local Web UI with synthetic API responses; never uses a real workspace.

Requires the optional Playwright package and a Chromium install. Examples:
  python scripts/check_web_layout.py --output /tmp/litatlas-web-check
  python scripts/check_web_layout.py --executable /path/to/chromium
"""
import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "openalex_api" / "static"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable")
    parser.add_argument("--output", type=Path, default=Path("/tmp/openalex-web-check"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    refs = ["https://openalex.org/W3", "https://openalex.org/W4", "https://openalex.org/W5"]
    records = {
        "W1": {
            "id": "https://openalex.org/W1",
            "title": "Synthetic weather preprint",
            "publication_year": 2022,
            "type": "preprint",
            "cited_by_count": 18,
            "referenced_works": [],
        },
        "W2": {
            "id": "https://openalex.org/W2",
            "doi": "https://doi.org/10.5194/gmd-9-3461-2023",
            "title": "Synthetic published weather paper",
            "publication_year": 2023,
            "type": "article",
            "cited_by_count": 145,
            "open_access": {"is_oa": True},
            "authorships": [{"author": {"id": "https://openalex.org/A1", "display_name": "Jane Lorenz"}}],
            "primary_location": {"source": {"id": "https://openalex.org/S1", "display_name": "Geoscientific Model Development"}},
            "counts_by_year": [
                {"year": 2023, "cited_by_count": 28},
                {"year": 2024, "cited_by_count": 54},
                {"year": 2025, "cited_by_count": 63},
            ],
            "referenced_works": refs,
            "lithub_enrichment": {
                "elh_id": "ELH-00000042",
                "doc_id": "lh_w2",
                "fulltext_available": True,
                "figure_count": 4,
                "figures_bundled": True,
                "in_overlay": True,
                "overlay_source": "crossref_api",
                "domain_tags": ["大气科学"],
                "bucket": "2023",
                "year_release_id": "rel_2023_v2",
            },
        },
        "W3": {
            "id": "https://openalex.org/W3",
            "title": "Synthetic reference W3",
            "publication_year": 2019,
            "type": "article",
            "cited_by_count": 320,
            "referenced_works": [],
        },
        "W4": {
            "id": "https://openalex.org/W4",
            "title": "Synthetic reference W4",
            "publication_year": 2020,
            "type": "article",
            "cited_by_count": 88,
            "referenced_works": ["https://openalex.org/W3"],
        },
        "W6": {"id": "https://openalex.org/W6", "title": "Synthetic missing reference field"},
    }
    arxiv_record = dict(
        id="arxiv:1001.0001",
        source="arxiv",
        title="Synthetic arXiv climate paper",
        authors="A. Example",
        abstract="Climate research",
        categories=["cs.AI"],
        first_submitted="2010-01-01",
        latest_submitted="2010-02-01",
        version_links=dict(preferred_openalex_id="W2", confirmed=[]),
    )
    state = {"failure": False, "mismatch": False, "work_filters": [], "version_groups": False}
    directories = {
        "domains": [dict(id="https://openalex.org/domains/3", display_name="Physical Sciences")],
        "fields": [dict(id="https://openalex.org/fields/19", display_name="Earth and Planetary Sciences")],
        "subfields": [dict(id="https://openalex.org/subfields/1907", display_name="Geology")],
        "countries": [dict(id="https://openalex.org/countries/US", display_name="United States")],
    }

    ready = {e: {"ready": True, "indexed_entities": 120} for e in ["works", "authors", "institutions", "sources", "topics"]}
    ready["funders"] = {"ready": False}
    status = {
        "application_version": "1.0.0",
        "auth_required": False,
        "search_ready": True,
        "metadata_ready": True,
        "metadata_complete": True,
        "ui": {
            "brand_emblem": "LAT",
            "brand_title": "Earth LitAtlas",
            "brand_subtitle": "文献检索与引文中台",
            "public_lithub_url": "http://lithub.test:8090",
            "public_lithub_label": "EarthLitHub 文献馆藏",
        },
        "overlay": {
            "enabled": True,
            "ready": True,
            "worker_ready": True,
            "works_count": 1280,
            "enrichment_count": 45600,
            "alias_count": 312,
            "suppressed_base_count": 94,
            "pending_jobs": 0,
            "updated_at": "2026-12-19T08:30:00Z",
            "watermarks_by_source": {
                "arxiv_oai": {
                    "latest_batch_id": "2026-12-18_to_2026-12-19_demo",
                    "latest_record_date": "2026-12-19",
                    "record_count": 420,
                    "updated_at": "2026-12-19T08:00:00Z",
                },
                "crossref_api": "2026-12-19T06:00:00Z",
                "lithub_enrichment": "rel_2026_v4",
            },
        },
        "arxiv": dict(ready=True, count=1, min_year=2010, release="fixture"),
        "generation": "synthetic_2026_09",
        "snapshot_date": "2026-09-15",
        "coverage": {
            "works": {"unique_entities": 492100000},
            "authors": {"unique_entities": 108200000},
            "institutions": {"unique_entities": 114000},
            "sources": {"unique_entities": 265000},
        },
        "search_coverage": {"engine": "manticore", "entities": ready, "published_scopes": ["earth_sciences"]},
    }

    def edge(wid):
        return {
            "id": "https://openalex.org/" + wid,
            "resolved": wid != "W5",
            "work": {
                "id": "https://openalex.org/" + wid,
                "title": "Synthetic reference " + wid,
                "publication_year": 2021,
                "doi": "https://doi.org/10.0000/" + wid,
            }
            if wid != "W5"
            else None,
        }

    def build_synthetic_network(focal_wid):
        focal_rec = records.get(focal_wid, records["W2"])
        if focal_wid == "W3":
            nodes = [
                {
                    "id": "W3",
                    "full_id": "https://openalex.org/W3",
                    "role": "focal",
                    "resolved": True,
                    "title": records["W3"]["title"],
                    "publication_year": 2019,
                    "cited_by_count": 320,
                    "dedup_cited_by_groups": 290,
                    "first_author": "Rossby",
                    "authors_preview": ["Carol Rossby"],
                    "venue": "Journal of Climate",
                    "is_oa": True,
                    "subgraph_in_degree": 2,
                    "subgraph_out_degree": 0,
                },
                {
                    "id": "W2",
                    "full_id": "https://openalex.org/W2",
                    "role": "citation",
                    "resolved": True,
                    "title": records["W2"]["title"],
                    "publication_year": 2023,
                    "cited_by_count": 145,
                    "dedup_cited_by_groups": 132,
                    "first_author": "Lorenz",
                    "authors_preview": ["Jane Lorenz"],
                    "venue": "GMD",
                    "is_oa": True,
                    "lithub_enrichment": records["W2"]["lithub_enrichment"],
                    "subgraph_in_degree": 0,
                    "subgraph_out_degree": 1,
                },
            ]
            edges = [{"source": "W2", "target": "W3", "kind": "focal_citation"}]
            return {
                "meta": {
                    "generation": "synthetic_2026_09",
                    "focal_id": "W3",
                    "scope": "record",
                    "total_references": 0,
                    "returned_references": 0,
                    "total_citations": 1,
                    "returned_citations": 1,
                    "cross_edges_count": 0,
                },
                "nodes": nodes,
                "edges": edges,
            }
        nodes = [
            {
                "id": "W2",
                "full_id": "https://openalex.org/W2",
                "role": "focal",
                "resolved": True,
                "title": focal_rec["title"],
                "publication_year": 2023,
                "doi": "https://doi.org/10.5194/gmd-9-3461-2023",
                "cited_by_count": 145,
                "dedup_cited_by_groups": 132,
                "first_author": "Lorenz",
                "authors_preview": ["Jane Lorenz"],
                "venue": "Geoscientific Model Development",
                "is_oa": True,
                "lithub_enrichment": records["W2"]["lithub_enrichment"],
                "subgraph_in_degree": 1,
                "subgraph_out_degree": 2,
            },
            {
                "id": "W3",
                "full_id": "https://openalex.org/W3",
                "role": "reference",
                "resolved": True,
                "title": "Foundational Baroclinic Instability Theory",
                "publication_year": 2018,
                "cited_by_count": 410,
                "dedup_cited_by_groups": 385,
                "first_author": "Charney",
                "authors_preview": ["J. Charney"],
                "venue": "Journal of Atmospheric Sciences",
                "is_oa": True,
                "lithub_enrichment": {"elh_id": "ELH-00000009", "fulltext_available": True},
                "subgraph_in_degree": 3,
                "subgraph_out_degree": 0,
            },
            {
                "id": "W4",
                "full_id": "https://openalex.org/W4",
                "role": "reference",
                "resolved": True,
                "title": "Global Reanalysis Data Assimilation",
                "publication_year": 2020,
                "cited_by_count": 195,
                "dedup_cited_by_groups": 180,
                "first_author": "Kalnay",
                "authors_preview": ["E. Kalnay"],
                "venue": "BAMS",
                "is_oa": False,
                "subgraph_in_degree": 1,
                "subgraph_out_degree": 1,
            },
            {
                "id": "W1",
                "full_id": "https://openalex.org/W1",
                "role": "citation",
                "resolved": True,
                "title": "Next-Gen Neural Earth System Forecast",
                "publication_year": 2025,
                "cited_by_count": 64,
                "dedup_cited_by_groups": 59,
                "first_author": "Bi",
                "authors_preview": ["K. Bi"],
                "venue": "Nature",
                "is_oa": True,
                "lithub_enrichment": {"elh_id": "ELH-00000188", "fulltext_available": True, "figure_count": 7},
                "subgraph_in_degree": 0,
                "subgraph_out_degree": 2,
            },
        ]
        edges = [
            {"source": "W2", "target": "W3", "kind": "focal_reference"},
            {"source": "W2", "target": "W4", "kind": "focal_reference"},
            {"source": "W1", "target": "W2", "kind": "focal_citation"},
            {"source": "W4", "target": "W3", "kind": "cross_citation"},
            {"source": "W1", "target": "W3", "kind": "cross_citation"},
        ]
        return {
            "meta": {
                "generation": "synthetic_2026_09",
                "focal_id": "W2",
                "scope": "record",
                "total_references": 18,
                "returned_references": 2,
                "total_citations": 145,
                "returned_citations": 1,
                "cross_edges_count": 2,
            },
            "nodes": nodes,
            "edges": edges,
        }

    def handle(route):
        url = urlsplit(route.request.url)
        path, params = url.path, parse_qs(url.query)
        if path == "/" or path.startswith("/assets/"):
            file = STATIC / ("index.html" if path == "/" else path.rsplit("/", 1)[-1])
            route.fulfill(path=str(file))
            return
        if path == "/status":
            data = status
        elif path == "/capabilities":
            data = {"exports": {"worker_ready": True}, "small_directories": {"entities": list(directories)}}
        elif path.removeprefix("/v1/") in directories:
            data = {"results": directories[path.removeprefix("/v1/")], "meta": {"count": 1, "next_cursor": None}}
        elif path == "/v1/exports":
            data = {"results": []}
        elif path == "/v1/arxiv/works":
            data = {"results": [arxiv_record], "meta": {"count": 1}}
        elif path == "/v1/arxiv/lookup":
            data = arxiv_record
        elif path.endswith("/citation-network"):
            wid = path.split("/")[-2]
            state["last_network_wid"] = wid
            state["last_network_params"] = params
            data = build_synthetic_network(wid)
        elif path.endswith("/version-group"):
            wid = path.split("/")[-2]
            data = dict(
                relationship_release="versions_fixture",
                generation="synthetic",
                state="confirmed",
                group_id="vg_" + "1" * 32,
                requested_openalex_id=wid,
                requested_record=records[wid],
                members=["W1", "W2"],
                preferred_openalex_id="W2",
                evidence=[dict(source_id="arxiv:1001.0001", rule="unique_exact_doi")],
                records=[dict(openalex_id=k, record=records[k]) for k in ["W1", "W2"]],
            )
            if state.get("notice"):
                data.update(state="unmatched", group_id=None, automatic_display_allowed=False)
        elif path.endswith("/version-candidates"):
            data = dict(
                relationship_release="versions_fixture",
                processing_state="processed",
                next_cursor=None,
                results=[
                    dict(
                        target_id="W6",
                        target=dict(title=records["W6"]["title"]),
                        evidence=dict(methods=["author_title_block"], conflicts=["weak_author_identity"]),
                    )
                ],
            )
        elif path.endswith("/versions"):
            data = {"results": []}
        elif path == "/v1/works/lookup":
            data = records[params["identifier"][0].removeprefix("https://openalex.org/")]
        elif path == "/v1/works":
            state["work_filters"].append(params.get("filter", [""])[0])
            state["last_work_params"] = params
            res = []
            for k in ("W1", "W2", "W6"):
                r = records[k]
                item = dict(r)
                if status.get("version_groups", {}).get("group_metrics_ready"):
                    item["citation_counts_summary"] = {"dedup_cited_by_groups": 42}
                    item["version_group_summary"] = {"state": "confirmed", "members": ["W1", "W2"], "group_cited_by_groups": 42}
                    if r["id"].endswith("/W1"):
                        item["preprint_warning"] = True
                    if r["id"].endswith("/W2"):
                        item["doi_conflict"] = True
                res.append(item)
            data = {"results": res, "meta": {"count": len(res), "overlay": {"included": True, "overlay_hit_ids": ["W2"]}}}
        elif path == "/v1/authors":
            state["last_author_params"] = params
            data = {"results": [{"id": "https://openalex.org/A1", "display_name": "A. Author", "country_code": "US"}], "meta": {"count": 1}}
        elif path == "/v1/works/batch":
            data = {"results": [{"input": "W2", "status": "found", "results": [records["W2"]]}]}
        elif path == "/v1/authors/batch":
            data = {"results": [{"input": "A1", "status": "found", "results": [{"id": "https://openalex.org/A1", "display_name": "A. Author"}]}]}
        elif path == "/v1/references/match":
            data = {"results": [{"status": "matched", "match": records["W2"], "candidates": []}]}
        elif path.endswith("/citation-counts"):
            data = {"local_cited_by_count": 12, "dedup_cited_by_groups": 10, "citing_dedup_reduction": 2, "resolved_reference_targets": 3}
        elif path == "/metrics":
            data = {"requests_total": 42, "slow_requests_total": 1, "overload_rejected_total": 0, "hot_cache": {"details": {"hits": 20, "entries": 10, "hit_rate": 0.8}}}
        elif path.endswith("/references"):
            if state["failure"]:
                route.fulfill(status=503, json={"detail": "Synthetic unavailable"})
                return
            wid = path.split("/")[-2]
            data = {
                "results": [] if wid != "W2" or state["mismatch"] else ([edge("W5")] if params.get("cursor") else [edge("W3"), edge("W4")]),
                "meta": {"next_cursor": "next" if wid == "W2" and not state["mismatch"] and not params.get("cursor") else None},
            }
        elif path.endswith("/citations"):
            data = {"results": [edge("W3")], "meta": {"next_cursor": None}}
        elif path.endswith("/related-works"):
            data = {"results": [], "meta": {}}
        else:
            raise AssertionError("Unexpected API request: " + route.request.url)
        route.fulfill(json=data)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=args.executable)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("http://openalex.test/**", handle)
        page.goto("http://openalex.test/")
        page.wait_for_load_state("networkidle")
        expect(page.locator("#workspace")).to_be_visible()
        expect(page.locator("#brand-title")).to_have_text("Earth LitAtlas")
        expect(page.locator("#link-lithub-ui")).to_be_visible()
        expect(page.locator("#label-lithub-ui")).to_have_text("EarthLitHub 文献馆藏")
        expect(page.locator("#service-version")).to_have_text("v1.0.0")
        expect(page.locator("#export-selected")).to_be_disabled()
        assert not page.locator("#advanced-filters").evaluate("(el)=>el.open")

        for width in [1440, 1024, 760, 390]:
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            assert page.locator("#results-title").bounding_box()["y"] < 1000, width
            page.screenshot(path=str(args.output / f"home-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})

        # 1. Dual Theme Toggle (Archival Vellum Light <-> Deep Ocean Nocturne Dark)
        assert page.locator("html").get_attribute("data-theme") == "light"
        page.locator("#btn-theme-toggle").click()
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.screenshot(path=str(args.output / "home-dark-1440.png"), full_page=True)
        page.locator("#btn-theme-toggle").click()
        assert page.locator("html").get_attribute("data-theme") == "light"

        # 2. Deep-Link Auto-Execution from LitHub (/?query=W2) + ELH Badge + LitHub Reader CTA
        page.goto("http://openalex.test/?query=W2")
        page.wait_for_load_state("networkidle")
        expect(page.locator("#detail .record-title")).to_have_text(records["W2"]["title"])
        expect(page.locator("#detail .record-meta .elh-chip")).to_have_text("ELH-00000042")
        expect(page.locator("#detail").get_by_role("link", name="去 LitHub 阅读全文 ↗")).to_have_attribute(
            "href", "http://lithub.test:8090/#reader=ELH-00000042"
        )
        page.screenshot(path=str(args.output / "search-detail-1440.png"), full_page=True)

        # 3. Interactive Citation Network Workspace (1-click jump, SVG rendering, dark screenshot, multi-hop drill-down)
        page.locator("#detail").get_by_role("button", name="展开引文网络").click()
        page.wait_for_load_state("networkidle")
        expect(page.locator("#view-network")).to_be_visible()
        expect(page.locator("#network-svg-stage svg.network-svg")).to_be_visible()
        expect(page.locator("#network-svg-stage .net-node-g")).to_have_count(4)
        expect(page.locator("#network-svg-stage .net-edge-cross")).to_have_count(2)
        assert state.get("last_network_wid") == "W2"
        page.screenshot(path=str(args.output / "citation-network-light-1440.png"), full_page=True)

        page.locator("#btn-theme-toggle").click()
        page.screenshot(path=str(args.output / "citation-network-dark-1440.png"), full_page=True)
        page.locator("#btn-theme-toggle").click()

        # Select reference node W3 and re-center graph (multi-hop exploration)
        page.locator('#network-svg-stage .net-node-g[data-node-id="W3"]').click()
        expect(page.locator("#network-inspector")).to_contain_text("Foundational Baroclinic Instability Theory")
        page.locator("#network-inspector").get_by_role("button", name="以此篇为新中心下钻").click()
        page.wait_for_load_state("networkidle")
        assert state.get("last_network_wid") == "W3"
        expect(page.locator("#network-history-bar")).to_contain_text("探索路径")

        # 4. Data Foundation & Overlay Watermarks View + Entities Directory View
        page.locator("#nav-view-foundation").click()
        page.wait_for_load_state("networkidle")
        expect(page.locator("#view-foundation")).to_be_visible()
        expect(page.locator("#foundation-body")).to_contain_text("arXiv OAI 持续增量")
        expect(page.locator("#foundation-body")).to_contain_text("OVL→W 自动晋升别名")
        page.screenshot(path=str(args.output / "foundation-1440.png"), full_page=True)

        page.locator("#nav-view-entities").click()
        expect(page.locator("#view-entities")).to_be_visible()
        expect(page.locator("#taxonomy-browser")).to_contain_text("Physical Sciences")
        page.screenshot(path=str(args.output / "entities-1440.png"), full_page=True)

        # Return to Search View & test 3-mode Overlay Switching (baseline vs overlay_only)
        page.locator("#nav-view-search").click()
        page.locator('[data-data-mode="baseline"]').click()
        page.locator("#query").fill("weather")
        page.locator("#search-button").click()
        page.wait_for_load_state("networkidle")
        assert state.get("last_work_params", {}).get("include_overlay") == ["false"]

        page.locator("#query").fill("")
        page.locator('[data-data-mode="overlay_only"]').click()
        page.wait_for_load_state("networkidle")
        assert state.get("last_work_params", {}).get("overlay_only") == ["true"]
        page.locator('[data-data-mode="merged"]').click()

        # 5. Taxonomy Hierarchy, URL Restoration, Relations, Version Groups & Workbench Regressions
        page.locator("#advanced-filters>summary").click()
        page.locator("#domain-filter").select_option("domains/3")
        page.locator("#field-filter").select_option("fields/19")
        page.locator("#subfield-filter").select_option("subfields/1907")
        page.locator("#query").fill("weather")
        page.locator("#search-button").click()
        expect(page.locator("#results .result-card")).to_have_count(3)
        assert "domain:domains/3" in state["work_filters"][-1] and "subfield:subfields/1907" in state["work_filters"][-1]
        page.reload()
        page.wait_for_load_state("networkidle")
        expect(page.locator("#domain-filter")).to_have_value("domains/3")
        expect(page.locator("#subfield-filter")).to_have_value("subfields/1907")
        page.locator("#clear-filters").click()

        def lookup(wid):
            page.locator("#query").fill(wid)
            page.locator("#search-button").click()
            expect(page.locator("#detail .record-title")).to_have_text(records[wid]["title"])
            page.get_by_role("tab", name="引用关系", exact=True).click()
            expect(page.locator("#edge-list")).to_have_attribute("aria-busy", "false")

        lookup("W1")
        expect(page.locator("[data-direction=references]")).to_have_text("参考文献 · 0")
        expect(page.locator("#edge-list")).to_contain_text("这不表示论文原文没有参考文献")
        page.locator("[data-direction=citations]").click()
        expect(page.locator("#edge-list")).to_contain_text("Synthetic reference W3")
        expect(page.locator("[data-direction=citations]")).to_have_attribute("aria-pressed", "true")
        page.locator("[data-direction=related-works]").click()
        expect(page.locator("#edge-list")).to_contain_text("源记录未提供相关文献")
        lookup("W2")
        expect(page.locator("[data-direction=references]")).to_have_text("参考文献 · 3")
        expect(page.locator("#edge-list .edge-item")).to_have_count(2)
        page.locator("#more-edges").click()
        expect(page.locator("#edge-list .edge-item")).to_have_count(3)
        expect(page.locator("#edge-list")).to_contain_text("https://openalex.org/W5")
        expect(page.locator("#more-edges")).to_be_hidden()
        state["failure"] = True
        page.locator("[data-direction=references]").click()
        expect(page.locator("#edge-list")).to_contain_text("关系查询失败")
        expect(page.locator("#edge-list .edge-item")).to_have_count(0)
        state.update(failure=False, mismatch=True)
        page.locator("[data-direction=references]").click()
        expect(page.locator("#edge-list")).to_contain_text("参考关系与源记录不一致")
        lookup("W6")
        expect(page.locator("[data-direction=references]")).to_have_text("参考文献")
        expect(page.locator("#relation-note")).to_contain_text("未提供结构化参考文献列表")
        page.get_by_role("tab", name="概览", exact=True).focus()
        page.keyboard.press("ArrowRight")
        expect(page.get_by_role("tab", name="引用关系", exact=True)).to_have_attribute("aria-selected", "true")

        status["version_groups"] = {"ready": True}
        page.goto("http://openalex.test/")
        page.wait_for_load_state("networkidle")
        page.locator("#query").fill("W1")
        page.locator("#search-button").click()
        expect(page.locator("#detail .record-title")).to_have_text(records["W2"]["title"])
        expect(page.locator(".version-group")).to_contain_text("命中记录 W1 · 当前显示 W2")
        page.locator(".version-group").get_by_role("button", name="其他版本 · " + records["W1"]["title"], exact=True).click()
        expect(page.locator("#detail .record-title")).to_have_text(records["W1"]["title"])
        expect(page.locator(".version-group")).to_contain_text("命中记录 W1 · 当前显示 W1")
        page.get_by_role("tab", name="引用关系", exact=True).click()
        expect(page.locator("[data-direction=references]")).to_have_text("参考文献 · 0")
        with page.expect_download() as download:
            page.get_by_role("button", name="下载版本组 JSON", exact=True).click()
        assert download.value.suggested_filename.startswith("vg_")

        status["version_groups"] = {"ready": False}
        page.goto("http://openalex.test/?author-query=Synthetic&oa-only=1")
        page.wait_for_load_state("networkidle")
        assert page.locator("#advanced-filters").evaluate("(el)=>el.open")
        expect(page.locator("#author-query")).to_have_value("Synthetic")
        expect(page.locator("#oa-only")).to_be_checked()
        expect(page.locator("#advanced-summary")).to_have_text("已启用 2 项条件")
        page.locator("#query").fill("weather")
        page.locator("#clear-filters").click()
        expect(page.locator("#query")).to_have_value("weather")
        expect(page.locator("#author-query")).to_have_value("")
        expect(page.locator("#oa-only")).not_to_be_checked()
        expect(page.locator("#filter-summary")).to_have_text("使用默认检索设置")
        assert "author-query" not in page.url and "oa-only" not in page.url

        page.locator("#search-button").click()
        expect(page.locator("#results .result-card")).to_have_count(3)
        page.locator("#results input[type=checkbox]").first.check()
        expect(page.locator("#selected-count")).to_contain_text("1 篇")
        expect(page.locator("#export-selected")).to_be_enabled()
        expect(page.locator("#export-query")).to_be_enabled()
        page.locator("#select-page").click()
        expect(page.locator("#selected-count")).to_contain_text("3 篇")
        page.locator("#query").fill("changed")
        expect(page.locator("#export-query")).to_be_disabled()
        page.locator("#entity").select_option("authors")
        expect(page.locator("#export-selected")).to_be_disabled()
        expect(page.locator("#select-page")).to_be_disabled()
        page.locator("#entity").select_option("works")

        # arXiv independent source mode
        page.locator('[data-data-mode="arxiv"]').click()
        expect(page.locator("#arxiv-category")).to_be_visible()
        expect(page.locator("#advanced-filters")).to_be_hidden()
        page.locator("#query").fill("climate")
        page.locator("#arxiv-author").fill("Example")
        page.locator("#search-button").click()
        expect(page.locator("#result-count")).to_contain_text("1 条 · arXiv")
        page.locator("#results .title-button").click()
        expect(page.locator("#detail .record-title")).to_have_text(records["W2"]["title"])
        page.get_by_role("button", name="当前为已确认发表版 · 切换到 arXiv 预印本").click()
        expect(page.locator("#detail .record-title")).to_have_text(arxiv_record["title"])
        expect(page.locator("#record-pane")).to_contain_text("arXiv 元数据未提供参考文献列表")

        page.locator('[data-data-mode="merged"]').click()
        expect(page.locator("#advanced-filters")).to_be_visible()

        status["version_groups"] = {"ready": True, "candidate_scope": "published text"}
        state["notice"] = False
        page.goto("http://openalex.test/")
        page.wait_for_load_state("networkidle")
        page.locator("#query").fill("W1")
        page.locator("#search-button").click()
        expect(page.locator("#detail .record-title")).to_have_text(records["W2"]["title"])
        pending = page.locator("details.version-group")
        expect(pending).to_contain_text("待审核版本候选 · 1 条")
        pending.locator("summary").click()
        expect(pending).to_contain_text("weak_author_identity")

        # v0.8/v0.9 UI controls: search folding, group citation sort, diagnostic tags, scope=group, author filters, Workbench view
        status["version_groups"] = {"ready": True, "search_folding": True, "group_metrics_ready": True}
        page.goto("http://openalex.test/")
        page.wait_for_load_state("networkidle")
        page.locator("#fold-versions").check()
        page.locator("#sort").select_option("group_cited_by_groups:desc")
        page.locator("#query").fill("weather")
        page.locator("#search-button").click()
        assert state.get("last_work_params", {}).get("fold_versions") == ["true"]
        assert state.get("last_work_params", {}).get("sort") == ["group_cited_by_groups:desc"]
        expect(page.locator("#results")).to_contain_text("去重被引 42")
        expect(page.locator("#results")).to_contain_text("DOI 冲突")
        expect(page.locator("#results")).to_contain_text("疑似误标预印本")
        expect(page.locator("#results")).to_contain_text("ELH-00000042")
        page.locator("#results .title-button").first.click()
        page.get_by_role("tab", name="引用关系").click()
        page.get_by_role("button", name="合并版本群 (group)").click()
        expect(page.locator("#relation-note")).to_contain_text("scope=group")

        page.locator("#entity").select_option("authors")
        page.locator("#advanced-filters>summary").click()
        page.locator("#author-affiliation-filter").fill("MIT")
        page.locator("#country-filter").fill("US")
        page.locator("#query").fill("Author")
        page.locator("#search-button").click()
        assert state.get("last_author_params", {}).get("affiliation_search") == ["MIT"]
        assert "country:US" in (state.get("last_author_params", {}).get("filter") or [""])[0]

        expect(page.locator("#active-chips .filter-chip")).to_have_count(2)
        page.locator("#active-chips .chip-remove").first.click()
        expect(page.locator("#active-chips .filter-chip")).to_have_count(1)

        page.locator("#nav-view-workbench").click()
        expect(page.locator("#view-workbench")).to_be_visible()
        page.locator("#btn-wb-batch").click()
        page.locator(".wb-textarea").fill("W2")
        page.get_by_role("button", name="开始批量查询").click()
        expect(page.locator("#workbench-body")).to_contain_text("唯一命中 1")
        page.screenshot(path=str(args.output / "workbench-1440.png"), full_page=True)

        page.locator("#btn-wb-monitor").click()
        expect(page.locator("#workbench-body")).to_contain_text("本 Worker 请求数")
        page.locator("#workbench-close").click()
        expect(page.locator("#view-search")).to_be_visible()

        for width in [1440, 1024, 760, 390]:
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        assert not errors, errors
        browser.close()

    result = {
        "passed": True,
        "widths": [1440, 1024, 760, 390],
        "synthetic_only": True,
        "checks": [
            "litatlas-five-views",
            "dual-theme-light-dark",
            "lithub-portal-and-elh-badges",
            "deep-link-auto-search",
            "overlay-three-modes",
            "citation-network-svg-and-multihop",
            "foundation-watermarks",
            "layout",
            "disclosures",
            "source-empty",
            "missing-field",
            "directions",
            "pagination",
            "unresolved-ID",
            "request-error",
            "source-mismatch",
            "keyboard-tabs",
            "query-URL",
            "filter-reset",
            "active-filter-chips",
            "workbench-batch",
            "workbench-monitor",
            "selection-count",
            "service-version",
            "taxonomy-hierarchy",
            "version-preference",
            "manual-version-selection",
            "version-group-download",
            "pending-version-candidates",
        ],
        "page_errors": errors,
    }
    (args.output / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
