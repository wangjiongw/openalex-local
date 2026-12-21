"""Read-only bounded Citation Network subgraph builder for OpenAlex Local.

Queries existing ClickHouse `references_out` / `references_in` tables, optional
`work_dedup_citations` / `version_metrics` tables, and `oa_overlay` without any
reindexing or mutation of frozen snapshot generations.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import HTTPException

from . import overlay_store, versions_reader, work_dedup_metrics
from .backend import Backend, database
from .model import canonical_id, numeric_id


def _resolve_focal_id(
    b: Backend,
    g: str,
    raw: str,
    *,
    use_ovl: bool,
    resolve_fn: Any = None,
) -> tuple[str, str]:
    if not raw or not isinstance(raw, str) or not raw.strip():
        raise ValueError("work identifier is required")
    s = raw.strip()
    cleaned = re.sub(r"^https?://(?:api\.)?openalex\.org/", "", s, flags=re.I)
    if re.fullmatch(r"W[1-9]\d*", cleaned, re.I):
        wid = cleaned.upper()
        return wid, wid
    if cleaned.startswith("OVL:doi:") or cleaned.startswith("OVL:arxiv:"):
        cand = overlay_store._normalize_work_id_candidate(cleaned)
        if not cand:
            raise ValueError("invalid work identifier: " + raw)
        focal = overlay_store.resolve_alias(b, cand) if use_ovl else cand
        return cand, focal
    if resolve_fn is not None:
        keys = resolve_fn(g, "works", s, None, include_overlay=use_ovl)
        if not keys:
            raise HTTPException(404, "work not present in local generation")
        return s, keys[0]
    raise ValueError("invalid work identifier: " + raw)


def _extract_best_pdf(rec: dict[str, Any]) -> str | None:
    for loc_key in ("best_oa_location", "primary_location"):
        loc = rec.get(loc_key)
        if isinstance(loc, dict) and loc.get("pdf_url"):
            return str(loc["pdf_url"])
    for loc in rec.get("locations") or []:
        if isinstance(loc, dict) and loc.get("pdf_url"):
            return str(loc["pdf_url"])
    oa_url = (rec.get("open_access") or {}).get("oa_url")
    if isinstance(oa_url, str) and re.search(r"\.pdf(?:$|\?)", oa_url, re.I):
        return oa_url
    return None


def _summarize_node(
    wid: str,
    rec: dict[str, Any] | None,
    *,
    role: str,
    dedup_info: dict[str, Any] | None,
    in_overlay: bool,
    lithub_enr: dict[str, Any] | None,
) -> dict[str, Any]:
    if not rec:
        return {
            "id": wid,
            "full_id": wid if wid.startswith("OVL:") else f"https://openalex.org/{wid}",
            "role": role,
            "resolved": False,
            "title": None,
            "publication_year": None,
            "doi": None,
            "type": None,
            "first_author": None,
            "authors_preview": [],
            "venue": None,
            "is_oa": False,
            "pdf_url": None,
            "cited_by_count": 0,
            "dedup_cited_by_groups": None,
            "in_overlay": in_overlay,
            "lithub_enrichment": lithub_enr,
            "subgraph_in_degree": 0,
            "subgraph_out_degree": 0,
        }

    authors: list[str] = []
    for a in (rec.get("authorships") or [])[:4]:
        if not isinstance(a, dict):
            continue
        name = (a.get("author") or {}).get("display_name") or a.get("raw_author_name")
        if name:
            authors.append(str(name))

    venue = ((rec.get("primary_location") or {}).get("source") or {}).get("display_name")
    raw_cites = int(rec.get("cited_by_count") or 0)
    dedup_cites = (
        int(dedup_info["dedup_cited_by_groups"])
        if dedup_info and dedup_info.get("dedup_cited_by_groups") is not None
        else (
            int((rec.get("citation_counts_summary") or {}).get("dedup_cited_by_groups"))
            if (rec.get("citation_counts_summary") or {}).get("dedup_cited_by_groups") is not None
            else None
        )
    )
    return {
        "id": wid,
        "full_id": rec.get("id") or (wid if wid.startswith("OVL:") else f"https://openalex.org/{wid}"),
        "role": role,
        "resolved": True,
        "title": rec.get("title") or rec.get("display_name") or wid,
        "publication_year": rec.get("publication_year"),
        "doi": rec.get("doi"),
        "type": rec.get("type"),
        "first_author": authors[0] if authors else None,
        "authors_preview": authors[:3],
        "venue": venue,
        "is_oa": bool((rec.get("open_access") or {}).get("is_oa")),
        "pdf_url": _extract_best_pdf(rec),
        "cited_by_count": raw_cites,
        "dedup_cited_by_groups": dedup_cites,
        "in_overlay": bool(in_overlay or wid.startswith("OVL:") or (lithub_enr or {}).get("in_overlay")),
        "lithub_enrichment": lithub_enr,
        "subgraph_in_degree": 0,
        "subgraph_out_degree": 0,
    }


def _fold_to_preferred(b: Backend, candidate_ids: list[str], exclude_set: set[str]) -> list[str]:
    """Fold W-IDs belonging to confirmed version groups to their preferred representative."""
    w_ids = [w for w in candidate_ids if w.startswith("W") and w[1:].isdigit()]
    if not w_ids or not versions_reader.status().get("ready"):
        return [w for w in candidate_ids if w not in exclude_set]
    from . import version_metrics

    v_map = version_metrics.summaries(b, w_ids)
    out: list[str] = []
    seen: set[str] = set()
    for wid in candidate_ids:
        rep = wid
        info = v_map.get(wid)
        if info and info.get("state") == "confirmed" and info.get("preferred_openalex_id"):
            rep = info["preferred_openalex_id"]
        if rep in exclude_set or rep in seen:
            continue
        seen.add(rep)
        out.append(rep)
    return out


def build_citation_network(
    b: Backend,
    meta: dict[str, Any],
    raw_work_id: str,
    *,
    fetch_details_fn: Any,
    resolve_fn: Any = None,
    scope: Literal["record", "group"] = "record",
    max_references: int = 24,
    max_citations: int = 24,
    sort: Literal["impact", "recent"] = "impact",
    include_overlay: bool = True,
    include_lithub: bool = True,
) -> dict[str, Any]:
    g = meta["generation"]
    gdb = database(g)
    use_ovl = bool(include_overlay and overlay_store.overlay_ready())
    requested_id, focal_id = _resolve_focal_id(
        b, g, raw_work_id, use_ovl=use_ovl, resolve_fn=resolve_fn
    )

    focal_docs = fetch_details_fn(b, g, [focal_id], include_overlay=use_ovl)
    if focal_id not in focal_docs:
        raise HTTPException(404, "work not present in local generation")
    focal_rec = focal_docs[focal_id]

    is_canonical_w = bool(focal_id.startswith("W") and focal_id[1:].isdigit())
    group_id_val: str | None = None
    group_members: list[str] = [focal_id]
    if scope == "group" and is_canonical_w and versions_reader.status().get("ready"):
        from . import version_metrics

        group_id_val, members, _ = version_metrics.group_members(b, focal_id)
        if members:
            group_members = list(members)
    focal_member_set = set(group_members) | {focal_id}
    member_nums = sorted({numeric_id(m) for m in group_members if m.startswith("W") and m[1:].isdigit()})

    # 1. Collect outgoing reference candidates (snapshot references_out + focal record referenced_works)
    ref_candidates: list[str] = []
    seen_refs: set[str] = set()
    total_references = 0

    if member_nums:
        num_csv = ",".join(str(x) for x in member_nums)
        cnt_row = b.ch(
            f"SELECT uniqExact(cited) n FROM {gdb}.references_out FINAL WHERE citing IN ({num_csv}) FORMAT JSONEachRow"
        )
        total_references = int(cnt_row[0]["n"]) if cnt_row else 0
        ref_rows = b.ch(
            f"SELECT DISTINCT cited FROM {gdb}.references_out FINAL WHERE citing IN ({num_csv}) ORDER BY cited DESC LIMIT 500 FORMAT JSONEachRow"
        )
        for r in ref_rows:
            wid = f"W{int(r['cited'])}"
            if wid not in focal_member_set and wid not in seen_refs:
                seen_refs.add(wid)
                ref_candidates.append(wid)

    for raw_ref in focal_rec.get("referenced_works") or []:
        cid = overlay_store._normalize_work_id_candidate(str(raw_ref))
        if not cid:
            continue
        if use_ovl and cid.startswith("OVL:"):
            cid = overlay_store.resolve_alias(b, cid)
        if cid not in focal_member_set and cid not in seen_refs:
            seen_refs.add(cid)
            ref_candidates.append(cid)
    if total_references < len(ref_candidates):
        total_references = len(ref_candidates)

    if scope == "group" and ref_candidates:
        ref_candidates = _fold_to_preferred(b, ref_candidates, focal_member_set)

    # 2. Collect incoming citation candidates (snapshot references_in, ranked via work_dedup_citations when available)
    cite_candidates: list[str] = []
    total_citations = 0
    if member_nums:
        num_csv = ",".join(str(x) for x in member_nums)
        cnt_row = b.ch(
            f"SELECT uniqExact(citing) n FROM {gdb}.references_in FINAL WHERE cited IN ({num_csv}) FORMAT JSONEachRow"
        )
        total_citations = int(cnt_row[0]["n"]) if cnt_row else 0
        if total_citations > 0:
            vstatus = versions_reader.status()
            v_manifest = versions_reader.published() if vstatus.get("ready") else None
            dedup_ready = bool(v_manifest and work_dedup_metrics.is_ready(v_manifest["release"]))
            fetch_cap = min(240, max(max_citations * 4, 80))
            if dedup_ready and sort == "impact":
                vdb = versions_reader.table(v_manifest)
                c_rows = b.ch(
                    f"SELECT DISTINCT r.citing AS citing, d.dedup_cited_by_groups AS score "
                    f"FROM (SELECT DISTINCT citing FROM {gdb}.references_in FINAL WHERE cited IN ({num_csv})) AS r "
                    f"LEFT JOIN (SELECT work_id, dedup_cited_by_groups FROM {vdb}.work_dedup_citations FINAL "
                    f"WHERE work_id IN (SELECT citing FROM {gdb}.references_in FINAL WHERE cited IN ({num_csv}))) AS d "
                    f"ON d.work_id = r.citing "
                    f"ORDER BY score DESC, citing DESC LIMIT {fetch_cap} FORMAT JSONEachRow"
                )
            else:
                c_rows = b.ch(
                    f"SELECT DISTINCT citing FROM {gdb}.references_in FINAL "
                    f"WHERE cited IN ({num_csv}) ORDER BY citing DESC LIMIT {fetch_cap} FORMAT JSONEachRow"
                )
            seen_cites: set[str] = set()
            for r in c_rows:
                wid = f"W{int(r['citing'])}"
                if wid not in focal_member_set and wid not in seen_cites:
                    seen_cites.add(wid)
                    cite_candidates.append(wid)

    if scope == "group" and cite_candidates:
        cite_candidates = _fold_to_preferred(b, cite_candidates, focal_member_set)

    # 3. Hydrate candidate details & rank top max_references / max_citations
    all_candidate_ids = sorted(set(ref_candidates) | set(cite_candidates))
    cand_docs = fetch_details_fn(b, g, all_candidate_ids, include_overlay=use_ovl) if all_candidate_ids else {}
    dedup_map = work_dedup_metrics.lookup(b, [focal_id] + all_candidate_ids)

    def _rank_key(wid: str) -> tuple[int, int, int, str]:
        doc = cand_docs.get(wid)
        resolved_flag = 1 if doc is not None else 0
        dedup_val = (dedup_map.get(wid) or {}).get("dedup_cited_by_groups")
        impact = int(dedup_val if dedup_val is not None else ((doc or {}).get("cited_by_count") or 0))
        year = int((doc or {}).get("publication_year") or 0)
        if sort == "recent":
            return (resolved_flag, year, impact, wid)
        return (resolved_flag, impact, year, wid)

    ranked_refs = sorted(ref_candidates, key=_rank_key, reverse=True)[:max_references]
    ranked_cites = sorted(cite_candidates, key=_rank_key, reverse=True)[:max_citations]
    unresolved_references = sum(1 for wid in ranked_refs if wid not in cand_docs)

    selected_ref_set = set(ranked_refs)
    selected_cite_set = set(ranked_cites)
    ordered_neighbor_ids: list[str] = []
    for wid in ranked_refs + ranked_cites:
        if wid not in ordered_neighbor_ids:
            ordered_neighbor_ids.append(wid)

    final_ids = [focal_id] + ordered_neighbor_ids
    final_docs: dict[str, dict[str, Any]] = {focal_id: focal_rec}
    for wid in ordered_neighbor_ids:
        if wid in cand_docs:
            final_docs[wid] = cand_docs[wid]

    ovl_sources = overlay_store.fetch_overlay_sources(b, final_ids) if use_ovl else {}
    lithub_map = (
        overlay_store.fetch_lithub_enrichments(b, final_docs)
        if (include_lithub and overlay_store.overlay_ready())
        else {}
    )

    # 4. Build subgraph edges (focal direct edges + internal neighbor cross-citations)
    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()

    def _add_edge(src: str, dst: str, kind: str) -> None:
        if src == dst or (src, dst) in seen_edges:
            return
        seen_edges.add((src, dst))
        edges.append({"source": src, "target": dst, "kind": kind})

    for wid in ranked_refs:
        _add_edge(focal_id, wid, "focal_reference")
    for wid in ranked_cites:
        _add_edge(wid, focal_id, "focal_citation")

    # Query internal cross-edges among all canonical W nodes in the subgraph
    subgraph_w_map: dict[int, str] = {}
    for wid in ordered_neighbor_ids:
        if wid.startswith("W") and wid[1:].isdigit():
            subgraph_w_map[int(wid[1:])] = wid
    for m in group_members:
        if m.startswith("W") and m[1:].isdigit():
            subgraph_w_map[int(m[1:])] = focal_id

    cross_edges_count = 0
    if len(subgraph_w_map) >= 2:
        sub_csv = ",".join(str(x) for x in sorted(subgraph_w_map))
        cross_rows = b.ch(
            f"SELECT DISTINCT citing, cited FROM {gdb}.references_out FINAL "
            f"WHERE citing IN ({sub_csv}) AND cited IN ({sub_csv}) AND citing != cited "
            "LIMIT 2000 FORMAT JSONEachRow"
        )
        for row in cross_rows:
            src_id = subgraph_w_map.get(int(row["citing"]))
            dst_id = subgraph_w_map.get(int(row["cited"]))
            if not src_id or not dst_id or src_id == dst_id:
                continue
            if src_id == focal_id or dst_id == focal_id:
                continue
            before = len(edges)
            _add_edge(src_id, dst_id, "cross_citation")
            if len(edges) > before:
                cross_edges_count += 1

    # Also capture cross-edges from Overlay referenced_works arrays when present
    if use_ovl and ovl_sources:
        final_set = set(final_ids)
        for src_id in ordered_neighbor_ids:
            if src_id not in ovl_sources or src_id not in final_docs:
                continue
            for raw_ref in final_docs[src_id].get("referenced_works") or []:
                dst_cand = overlay_store._normalize_work_id_candidate(str(raw_ref))
                if dst_cand and dst_cand.startswith("OVL:"):
                    dst_cand = overlay_store.resolve_alias(b, dst_cand)
                if dst_cand and dst_cand in final_set and dst_cand != src_id and dst_cand != focal_id:
                    before = len(edges)
                    _add_edge(src_id, dst_cand, "cross_citation")
                    if len(edges) > before:
                        cross_edges_count += 1

    # 5. Assemble nodes & local subgraph degrees
    in_deg: dict[str, int] = {wid: 0 for wid in final_ids}
    out_deg: dict[str, int] = {wid: 0 for wid in final_ids}
    for e in edges:
        out_deg[e["source"]] = out_deg.get(e["source"], 0) + 1
        in_deg[e["target"]] = in_deg.get(e["target"], 0) + 1

    nodes: list[dict[str, Any]] = []
    for wid in final_ids:
        if wid == focal_id:
            role = "focal"
        elif wid in selected_ref_set and wid in selected_cite_set:
            role = "bidirectional"
        elif wid in selected_ref_set:
            role = "reference"
        else:
            role = "citation"
        node_obj = _summarize_node(
            wid,
            final_docs.get(wid),
            role=role,
            dedup_info=dedup_map.get(wid),
            in_overlay=(wid in ovl_sources),
            lithub_enr=lithub_map.get(wid),
        )
        node_obj["subgraph_in_degree"] = in_deg.get(wid, 0)
        node_obj["subgraph_out_degree"] = out_deg.get(wid, 0)
        nodes.append(node_obj)

    return {
        "meta": {
            "generation": g,
            "complete": meta.get("complete", False),
            "requested_id": requested_id,
            "focal_id": focal_id,
            "scope": scope,
            "group_id": group_id_val,
            "group_members": group_members if scope == "group" else None,
            "sort": sort,
            "include_overlay": use_ovl,
            "total_references": total_references,
            "returned_references": len(ranked_refs),
            "unresolved_references": unresolved_references,
            "total_citations": total_citations,
            "returned_citations": len(ranked_cites),
            "cross_edges_count": cross_edges_count,
            "nodes_count": len(nodes),
            "edges_count": len(edges),
        },
        "nodes": nodes,
        "edges": edges,
    }
