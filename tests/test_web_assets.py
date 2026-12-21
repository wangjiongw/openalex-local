"""Regression tests for packaged OpenAlex Local Web UI static assets, ES modules, and CSP safety."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openalex_api import api, config

STATIC_DIR = Path(__file__).resolve().parents[1] / "openalex_api" / "static"
JS_MODULES = [
    "app.js",
    "ui_icons.js",
    "ui_charts.js",
    "ui_network.js",
    "ui_format.js",
    "ui_state.js",
    "ui_tools.js",
]
EXPECTED_ASSETS = ["index.html", "app.css", *JS_MODULES]


def test_static_assets_flat_and_csp_compliant():
    for name in EXPECTED_ASSETS:
        path = STATIC_DIR / name
        assert path.is_file(), f"missing static asset: {name}"

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<script type="module" src="(?:\./|/)assets/app\.js(?:\?v=[^"]+)?"></script>', html)
    assert re.search(r'<link rel="stylesheet" href="(?:\./|/)assets/app\.css(?:\?v=[^"]+)?">', html)
    # Strict CSP forbids inline scripts, inline event handlers, and inline style attributes
    assert not re.search(r"<script(?![^>]*\bsrc=)", html, re.IGNORECASE)
    assert not re.search(r"\bon[a-z]+\s*=", html, re.IGNORECASE)
    assert not re.search(r"\bstyle\s*=", html, re.IGNORECASE)

    # All required UI DOM IDs across the 5 workspaces and layout checks
    for dom_id in [
        "workspace",
        "connection",
        "brand-emblem",
        "brand-title",
        "brand-subtitle",
        "link-lithub-ui",
        "service-version",
        "snapshot-date",
        "generation",
        "works-count",
        "authors-count",
        "entity-count",
        "availability",
        "btn-theme-toggle",
        "quick-jump-form",
        "quick-jump-input",
        "view-search",
        "view-network",
        "view-entities",
        "view-workbench",
        "view-foundation",
        "network-root",
        "search-form",
        "query",
        "search-button",
        "results",
        "results-title",
        "detail",
        "active-chips",
        "query-timing",
        "advanced-filters",
        "advanced-summary",
        "filter-summary",
        "export-panel",
        "export-selected",
        "export-query",
        "other-collections",
        "workbench-panel",
        "workbench-body",
        "btn-wb-batch",
        "btn-wb-match",
        "btn-wb-library",
        "btn-wb-exports",
        "btn-wb-monitor",
        "basket-badge",
        "toast",
        "author-suggest",
        "institution-suggest",
        "topic-suggest",
        "source-suggest",
    ]:
        assert f'id="{dom_id}"' in html, f"missing DOM id={dom_id}"

    # Verify ES module imports resolve to flat static files and zero innerHTML or inline style= is used
    for js_name in JS_MODULES:
        source = (STATIC_DIR / js_name).read_text(encoding="utf-8")
        assert ".innerHTML" not in source, f"disallowed innerHTML in {js_name}"
        for imported in re.findall(r'from\s+["\']\.\/([^"\'?]+)(?:\?[^"\']*)?["\']', source):
            assert (STATIC_DIR / imported).is_file(), f"broken ES module import {imported} in {js_name}"


def test_fastapi_serves_all_modular_static_assets_with_csp(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENALEX_HOME", str(tmp_path))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config.init()
    client = TestClient(api.app)

    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers.get("content-type", "")
    csp = root.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp

    for asset, expected_mime in [
        ("app.css", "text/css"),
        *[(m, "javascript") for m in JS_MODULES],
    ]:
        res = client.get(f"/assets/{asset}")
        assert res.status_code == 200, f"failed to serve /assets/{asset}"
        assert expected_mime in res.headers.get("content-type", "").lower()
        assert len(res.text) > 100


@pytest.mark.skipif(shutil.which("node") is None, reason="node runtime not installed")
def test_ui_format_module_pure_helpers():
    script = """
import * as fmt from './openalex_api/static/ui_format.js';
const rec = {
  id: 'https://openalex.org/W2337225114',
  doi: 'https://doi.org/10.5194/gmd-9-3461-2016',
  title: 'Global Atmospheric Modeling',
  publication_year: 2016,
  type: 'article',
  authorships: [{ author: { display_name: 'Jane Doe' } }, { author: { display_name: 'John Smith' } }],
  primary_location: { source: { display_name: 'Geoscientific Model Development' }, landing_page_url: 'https://example.org/landing', is_oa: true, version: 'publishedVersion' },
  best_oa_location: { source: { display_name: 'GMD Open' }, pdf_url: 'https://example.org/paper.pdf', is_oa: true, version: 'publishedVersion', license: 'cc-by' },
  biblio: { volume: '9', issue: '10', first_page: '3461', last_page: '3480' },
  abstract_inverted_index: { Global: [0], climate: [1], model: [2] },
  lithub_enrichment: {
    elh_id: 'ELH-00000128',
    doc_id: 'doc_128',
    fulltext_available: true,
    figure_count: 6,
    figures_bundled: true,
    in_overlay: true,
    overlay_source: 'crossref_api',
    domain_tags: ['大气科学']
  }
};
const out = {
  shortId: fmt.shortId(rec.id),
  cleanDoi: fmt.cleanDoi(rec.doi),
  abstract: fmt.reconstructAbstract(rec.abstract_inverted_index),
  bibtex: fmt.formatBibtex(rec),
  apa: fmt.formatApa(rec),
  ris: fmt.formatRis(rec),
  locations: fmt.extractLocations(rec),
  badges: fmt.extractLithubBadges(rec),
  links: fmt.buildLithubLinks('http://companion.example:8090/', rec),
  unsafeLinks: fmt.buildLithubLinks('javascript:alert(1)', rec),
  host: fmt.formatEndpointHost('http://companion.example:8090')
};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(STATIC_DIR.parents[1]),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["shortId"] == "W2337225114"
    assert out["cleanDoi"] == "10.5194/gmd-9-3461-2016"
    assert out["abstract"] == "Global climate model"
    assert "@article{doe2016_" in out["bibtex"]
    assert "pages = {3461--3480}" in out["bibtex"]
    assert "Jane Doe, John Smith. (2016). Global Atmospheric Modeling." in out["apa"]
    assert "TY  - JOUR" in out["ris"] and "DO  - 10.5194/gmd-9-3461-2016" in out["ris"]
    assert len(out["locations"]) == 2
    assert out["locations"][0]["pdf_url"] == "https://example.org/paper.pdf"

    badge_texts = [b["text"] for b in out["badges"]]
    assert badge_texts[0] == "ELH-00000128"
    assert "全文就绪" in badge_texts
    assert "图表 6" in badge_texts
    assert "大气科学" in badge_texts
    assert out["links"]["readerUrl"] == "http://companion.example:8090/#reader=ELH-00000128"
    assert out["links"]["paperUrl"] == "http://companion.example:8090/#paper=ELH-00000128"
    assert out["unsafeLinks"]["readerUrl"] == ""
    assert out["host"] == "companion.example:8090"
