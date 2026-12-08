"""Unit tests for v0.7.0 Earth-focused retrieval, version metrics, and diagnostics."""
import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from openalex_api import api, query, version_metrics, versions_reader


def test_work_diagnostics_doi_conflict_and_preprint_warning():
    clean_article = {
        "id": "https://openalex.org/W1",
        "type": "article",
        "doi": "https://doi.org/10.1029/2023GL100001",
        "ids": {"doi": "https://doi.org/10.1029/2023gl100001"},
        "primary_location": {"source": {"display_name": "Geophysical Research Letters", "type": "journal"}},
    }
    assert version_metrics.work_diagnostics(clean_article) == {
        "doi_conflict": False,
        "preprint_warning": False,
    }

    conflicted = {
        "id": "https://openalex.org/W2",
        "type": "article",
        "doi": "https://doi.org/10.1029/2023GL100001",
        "ids": {"doi": "https://doi.org/10.1029/2023GL999999"},
        "primary_location": {"source": {"display_name": "Geophysical Research Letters", "type": "journal"}},
    }
    assert version_metrics.doi_conflict(conflicted) is True
    assert version_metrics.preprint_warning(conflicted) is False

    mislabeled_preprint = {
        "id": "https://openalex.org/W3",
        "type": "article",
        "doi": "https://doi.org/10.48550/arXiv.2304.02948",
        "ids": {"doi": "https://doi.org/10.48550/arXiv.2304.02948"},
        "primary_location": {"source": {"display_name": "arXiv", "type": "repository"}},
    }
    assert version_metrics.preprint_warning(mislabeled_preprint) is True
    assert version_metrics.doi_conflict(mislabeled_preprint) is False

    proper_preprint = dict(mislabeled_preprint, type="preprint")
    assert version_metrics.preprint_warning(proper_preprint) is False


def test_choose_preferred_prefers_clean_journal_over_mislabeled_preprint():
    preprint_mislabeled = {
        "id": "https://openalex.org/W10",
        "type": "article",
        "doi": "https://doi.org/10.48550/arXiv.2304.02948",
        "cited_by_count": 500,
        "primary_location": {"source": {"display_name": "arXiv", "type": "repository"}},
    }
    published_journal = {
        "id": "https://openalex.org/W20",
        "type": "article",
        "doi": "https://doi.org/10.1038/s41586-024-00001-x",
        "cited_by_count": 100,
        "biblio": {"volume": "630", "first_page": "12"},
        "primary_location": {"source": {"display_name": "Nature", "type": "journal"}},
    }
    pref, reason = version_metrics.choose_preferred(
        ["W10", "W20"],
        {"W10": preprint_mislabeled, "W20": published_journal},
        original_preferred="W10",
    )
    assert pref == "W20"
    assert reason == "refined_canonical_preference"


def test_query_author_institution_alias_and_affiliation_search():
    body = query.query("authors", search="Lei Bai", filters="institution:I4391012619", affiliation_institution_ids=["I4391012619", "I4210100255"])
    flt = body["query"]["bool"]["filter"]
    assert any(c == {"term": {"institution_id": "I4391012619"}} for c in flt)
    assert any(
        isinstance(c, dict) and c.get("bool", {}).get("should") == [
            {"term": {"institution_id": "I4391012619"}},
            {"term": {"institution_id": "I4210100255"}},
        ]
        for c in flt
    )
    with pytest.raises(ValueError, match="affiliation_search applies only to authors"):
        query.query("works", affiliation_institution_ids=["I1"])


def test_title_equal_filter_adds_lexical_prefilter_only_when_search_empty():
    q_standalone = api.title_equal_filter({"match_all": {}}, "FengWu: Weather Forecast 2023", has_search=False)
    must = q_standalone["bool"]["must"]
    assert len(must) == 2
    assert must[1]["multi_match"]["fields"] == ["name"]
    assert "fengwu" in must[1]["multi_match"]["query"]
    assert q_standalone["bool"]["filter"] == [{"term": {"name_exact": "fengwu weather forecast 2023"}}]

    q_with_search = api.title_equal_filter({"match_all": {}}, "FengWu: Weather Forecast 2023", has_search=True)
    assert len(q_with_search["bool"]["must"]) == 1


def test_authors_batch_endpoint_handles_orcid_id_missing_and_ambiguous(monkeypatch):
    fake_backend = Mock()
    fake_backend.resolve_many.return_value = {
        "0000-0001-2345-6789": ["A1"],
        "0000-0002-0000-0000": ["A2", "A3"],
    }
    fake_backend.details.return_value = {
        "A1": {"id": "https://openalex.org/A1", "display_name": "Alice"},
        "A2": {"id": "https://openalex.org/A2", "display_name": "Bob 1"},
        "A3": {"id": "https://openalex.org/A3", "display_name": "Bob 2"},
        "A9": {"id": "https://openalex.org/A9", "display_name": "Carol"},
    }
    monkeypatch.setattr(api, "backend", lambda: fake_backend)
    monkeypatch.setattr(api, "generation", lambda: {"generation": "test_gen"})
    monkeypatch.setattr(api, "config", lambda: {"auth_required": False, "qps": 0, "concurrency": 0, "query_timeout": 15})

    client = TestClient(api.app)
    resp = client.post(
        "/v1/authors/batch?select=id,display_name",
        json={
            "identifiers": [
                "https://orcid.org/0000-0001-2345-6789",
                "0000-0002-0000-0000",
                "A9",
                "A404",
            ]
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["generation"] == "test_gen"
    statuses = [item["status"] for item in data["results"]]
    assert statuses == ["found", "ambiguous", "found", "not_found"]
    assert data["results"][0]["results"] == [{"id": "https://openalex.org/A1", "display_name": "Alice"}]
    assert len(data["results"][1]["results"]) == 2
    assert data["results"][2]["results"] == [{"id": "https://openalex.org/A9", "display_name": "Carol"}]
    assert data["results"][3]["results"] == []


def test_works_batch_selects_version_group_summary_and_diagnostics(monkeypatch):
    fake_backend = Mock()
    fake_backend.resolve_many.return_value = {}
    fake_backend.details.return_value = {
        "W10": {
            "id": "https://openalex.org/W10",
            "type": "article",
            "doi": "https://doi.org/10.48550/arXiv.2304.02948",
            "ids": {"doi": "https://doi.org/10.1038/conflict"},
            "primary_location": {"source": {"display_name": "arXiv", "type": "repository"}},
        }
    }
    monkeypatch.setattr(api, "backend", lambda: fake_backend)
    monkeypatch.setattr(api, "generation", lambda: {"generation": "test_gen"})
    monkeypatch.setattr(api, "config", lambda: {"auth_required": False, "qps": 0, "concurrency": 0, "query_timeout": 15})
    monkeypatch.setattr(
        version_metrics,
        "summaries",
        lambda b, ids, manifest=None: {
            "W10": {
                "group_id": "vg_abc",
                "preferred_openalex_id": "W20",
                "versions_count": 2,
                "group_cited_by_count": 42,
                "metrics_ready": True,
            }
        },
    )

    client = TestClient(api.app)
    resp = client.post(
        "/v1/works/batch?select=id,doi_conflict,preprint_warning,version_group_summary",
        json={"identifiers": ["W10"]},
    )
    assert resp.status_code == 200
    rec = resp.json()["results"][0]["results"][0]
    assert rec["doi_conflict"] is True
    assert rec["preprint_warning"] is True
    assert rec["version_group_summary"]["group_id"] == "vg_abc"
    assert rec["version_group_summary"]["group_cited_by_count"] == 42


def test_fold_work_results_deduplicates_group_and_hydrates_preferred(monkeypatch):
    fake_backend = Mock()
    fake_backend.details.return_value = {
        "W20": {"id": "https://openalex.org/W20", "title": "Published version"}
    }
    monkeypatch.setattr(
        version_metrics,
        "summaries",
        lambda b, ids, manifest=None: {
            "W10": {"group_id": "vg_1", "preferred_openalex_id": "W20", "versions_count": 2, "group_cited_by_count": 55},
            "W11": {"group_id": "vg_1", "preferred_openalex_id": "W20", "versions_count": 2, "group_cited_by_count": 55},
        },
    )
    records = [
        {"id": "https://openalex.org/W10", "title": "Preprint 1", "relevance_score": 9.5},
        {"id": "https://openalex.org/W11", "title": "Preprint 2", "relevance_score": 8.0},
        {"id": "https://openalex.org/W99", "title": "Unmatched"},
    ]
    folded, collapsed = version_metrics.fold_work_results(fake_backend, "test_gen", records)
    assert collapsed == 1
    assert [r["id"] for r in folded] == ["https://openalex.org/W20", "https://openalex.org/W99"]
    assert folded[0]["relevance_score"] == 9.5
    assert folded[0]["version_group_summary"]["group_cited_by_count"] == 55


def test_build_group_metrics_deduplicates_citations_and_citing_groups(tmp_path, monkeypatch):
    version_metrics.clear_cache()
    monkeypatch.setattr(version_metrics, "ROOT", tmp_path)
    (tmp_path / "var/versions/rel_1").mkdir(parents=True)
    manifest = {"release": "rel_1", "generation": "gen_1", "schema": 2}
    monkeypatch.setattr(versions_reader, "published", lambda rel=None: manifest)
    monkeypatch.setattr(versions_reader, "table", lambda m: "oa_v_rel_1")

    inserted = []

    class FakeBackend:
        def __init__(self):
            self.calls = 0

        def ch(self, sql, data=None):
            if sql.startswith("CREATE TABLE"):
                return []
            if sql.startswith("INSERT INTO"):
                for line in data.splitlines():
                    if line:
                        inserted.append(json.loads(line))
                return []
            if "FROM oa_v_rel_1.groups" in sql:
                self.calls += 1
                if self.calls == 1:
                    return [{
                        "id": "vg_1",
                        "payload": json.dumps({
                            "group_id": "vg_1",
                            "members": ["W10", "W20"],
                            "preferred_openalex_id": "W10",
                            "automatic_display_allowed": True,
                        }),
                    }]
                return []
            if "FROM oa_gen_1.references_in" in sql:
                # W100 cites BOTH W10 and W20; W200 cites W10; W201 cites W20 (and W200/W201 share citing group vg_citer)
                return [
                    {"cited": 10, "citing": 100},
                    {"cited": 20, "citing": 100},
                    {"cited": 10, "citing": 200},
                    {"cited": 20, "citing": 201},
                ]
            if "FROM oa_v_rel_1.members" in sql:
                return [
                    {"id": "W200", "group_id": "vg_citer"},
                    {"id": "W201", "group_id": "vg_citer"},
                ]
            if "FROM oa_gen_1.references_out" in sql:
                # W10 cites W500, W501; W20 cites W501, W502 -> 3 unique refs
                return [
                    {"citing": 10, "cited": 500},
                    {"citing": 10, "cited": 501},
                    {"citing": 20, "cited": 501},
                    {"citing": 20, "cited": 502},
                ]
            return []

        def details(self, g, entity, keys):
            return {
                "W10": {
                    "id": "https://openalex.org/W10",
                    "type": "preprint",
                    "cited_by_count": 2,
                    "doi": "https://doi.org/10.48550/arXiv.2304.00001",
                },
                "W20": {
                    "id": "https://openalex.org/W20",
                    "type": "article",
                    "cited_by_count": 2,
                    "doi": "https://doi.org/10.1029/2023GL000001",
                    "primary_location": {"source": {"display_name": "GRL", "type": "journal"}},
                },
            }

    progress = version_metrics.build_group_metrics(FakeBackend(), release="rel_1", batch_size=10)
    assert progress["state"] == "complete"
    assert progress["processed_groups"] == 1
    assert progress["preferred_changed"] == 1
    assert len(inserted) == 1
    payload = json.loads(inserted[0]["payload"])
    assert payload["preferred_openalex_id"] == "W20"
    assert payload["original_preferred_openalex_id"] == "W10"
    assert payload["group_cited_by_count"] == 3  # W100, W200, W201 (NOT 4!)
    assert payload["group_cited_by_groups"] == 2  # W100, vg_citer
    assert payload["raw_cited_by_count_sum"] == 4
    assert payload["group_referenced_works_count"] == 3  # W500, W501, W502


def test_citation_counts_summary_and_citing_dedup_reduction(monkeypatch):
    monkeypatch.setattr(
        version_metrics,
        "summaries",
        lambda b, ids, manifest=None: {
            "W10": {
                "group_id": "vg_1",
                "state": "matched",
                "relation_type": "version_group",
                "members": ["W10", "W20"],
                "preferred_openalex_id": "W20",
                "versions_count": 2,
                "group_cited_by_count": 4326,
                "group_cited_by_groups": 4209,
                "citing_dedup_reduction": 117,
                "group_referenced_works_count": 50,
                "metrics_ready": True,
            }
        },
    )
    docs = {
        "W10": {"id": "https://openalex.org/W10", "cited_by_count": 4224, "referenced_works": ["W1"]},
        "W99": {"id": "https://openalex.org/W99", "cited_by_count": 12, "referenced_works": ["W1", "W2"]},
    }
    res = version_metrics.citation_counts_summaries(Mock(), docs)
    assert res["W10"]["group_cited_by_count"] == 4326
    assert res["W10"]["group_cited_by_groups"] == 4209
    assert res["W10"]["citing_dedup_reduction"] == 117
    assert res["W10"]["metrics_ready"] is True
    assert res["W99"]["group_id"] is None
    assert res["W99"]["group_cited_by_groups"] == 12
    assert res["W99"]["citing_dedup_reduction"] == 0


def test_author_works_index_prefilter_sql():
    from openalex_api import author_works_index

    sql = author_works_index.prefilter_sql(
        "full_20260908",
        [
            ("authorships.author.id", "https://openalex.org/A5100636286|A5028486493"),
            ("authorships.author.orcid", "https://orcid.org/0000-0001-2345-6789"),
            ("publication_year", "2020..2026"),
        ],
    )
    assert "oa_full_20260908.author_works_index" in sql
    assert "author_id IN ('A5100636286','A5028486493')" in sql
    assert "orcid IN ('0000-0001-2345-6789')" in sql
    assert author_works_index.prefilter_sql("full_20260908", [("authorships.author.id", "!A1")]) is None

