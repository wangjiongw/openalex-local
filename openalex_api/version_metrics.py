"""Version-group deduplicated metrics, preferred-version refinement, and local work diagnostics.

This module is an independent read/enrichment layer on top of published relationship
releases. It never modifies original OpenAlex work JSON or schema-1/schema-2
signature-pinned matching modules.
"""
import json
import re
import time

import orjson

from . import versions_reader as pipeline
from .backend import database, sql_list, sql_string
from .config import ROOT, atomic_json
from .model import canonical_id, doi, numeric_id
from .version_groups import notice

PREPRINT_DOI_PREFIXES = (
    "10.48550/arxiv.",
    "10.1101/",
    "10.31223/",
    "10.1002/essoar.",
    "10.22541/",
    "10.5194/egusphere-",
    "10.21203/",
    "10.2139/ssrn.",
    "10.26434/",
    "10.36227/",
    "10.31219/",
    "10.31234/",
    "10.31235/",
    "10.20944/preprints",
)
PREPRINT_SOURCE_RE = re.compile(
    r"\b(arxiv|biorxiv|medrxiv|eartharxiv|essoar|ess open archive|egusphere|chemrxiv|techrxiv|ssrn|research square|preprints\.org|osf preprints|engrxiv|psyarxiv|socarxiv)\b",
    re.IGNORECASE,
)
_METRICS_TABLE_CACHE: dict[str, bool] = {}


def doi_conflict(record: dict) -> bool:
    """Return True when top-level work.doi and work.ids.doi both exist and disagree."""
    top = doi(record.get("doi"))
    nested = doi((record.get("ids") or {}).get("doi"))
    return bool(top and nested and top != nested)


def is_preprint_like(record: dict) -> bool:
    """Detect whether a work record is a preprint by type, DOI prefix, or repository source."""
    wtype = (record.get("type") or "").strip().lower()
    if wtype == "preprint":
        return True
    work_doi = doi(record.get("doi")) or doi((record.get("ids") or {}).get("doi")) or ""
    if work_doi and any(work_doi.startswith(prefix) for prefix in PREPRINT_DOI_PREFIXES):
        return True
    primary = (record.get("primary_location") or {}).get("source") or {}
    source_name = primary.get("display_name") or ""
    source_type = (primary.get("type") or "").strip().lower()
    if source_name and PREPRINT_SOURCE_RE.search(source_name):
        return True
    if source_type == "repository" and work_doi and "arxiv" in work_doi:
        return True
    return False


def preprint_warning(record: dict) -> bool:
    """Return True when a preprint-like record is mislabeled as a non-preprint type (e.g. article)."""
    wtype = (record.get("type") or "").strip().lower()
    return wtype != "preprint" and is_preprint_like(record)


def work_diagnostics(record: dict) -> dict:
    """Lightweight, zero-external-call bibliographic diagnostics for a single work record."""
    return {
        "doi_conflict": doi_conflict(record),
        "preprint_warning": preprint_warning(record),
    }


def _venue_tier(record: dict) -> int:
    """Higher is better: published journal article > conference/book > other > preprint."""
    if is_preprint_like(record):
        return 0
    wtype = (record.get("type") or "").strip().lower()
    primary = (record.get("primary_location") or {}).get("source") or {}
    source_type = (primary.get("type") or "").strip().lower()
    if wtype in ("article", "review") and source_type == "journal":
        return 4
    if wtype in ("article", "review"):
        return 3
    if wtype in ("book", "book-chapter", "monograph", "proceedings-article"):
        return 2
    return 1


def choose_preferred(members: list[str], records: dict[str, dict], original_preferred: str | None = None) -> tuple[str | None, str]:
    """Select the canonical preferred OpenAlex ID for a version group.

    Prioritizes clean, non-retracted, non-preprint published journal records without
    DOI conflicts over preprints or conflicted records, while staying deterministic.
    """
    candidates = [m for m in members if m in records]
    if not candidates:
        return original_preferred, "missing_records"

    def rank_key(wid: str):
        rec = records[wid]
        clean_notice = 0 if notice(rec) else 1
        tier = _venue_tier(rec)
        no_conflict = 0 if doi_conflict(rec) else 1
        has_doi = 1 if (doi(rec.get("doi")) or doi((rec.get("ids") or {}).get("doi"))) else 0
        biblio = rec.get("biblio") or {}
        has_biblio = 1 if (biblio.get("volume") or biblio.get("first_page") or biblio.get("issue")) else 0
        is_orig = 1 if wid == original_preferred else 0
        cites = int(rec.get("cited_by_count") or 0)
        return (clean_notice, tier, no_conflict, has_doi, has_biblio, is_orig, cites, wid)

    best = max(candidates, key=rank_key)
    if best == original_preferred:
        return best, "unchanged"
    return best, "refined_canonical_preference"


def has_metrics_table(backend, manifest: dict) -> bool:
    """Check whether the materialized group_metrics table exists for the given release."""
    rel = manifest["release"]
    if rel in _METRICS_TABLE_CACHE:
        return _METRICS_TABLE_CACHE[rel]
    db = pipeline.table(manifest)
    try:
        rows = backend.ch(
            f"SELECT count() n FROM system.tables WHERE database={sql_string(db)} AND name='group_metrics' FORMAT JSONEachRow"
        )
        exists = bool(rows and int(rows[0].get("n", 0)) > 0)
    except Exception:
        exists = False
    _METRICS_TABLE_CACHE[rel] = exists
    return exists


def clear_cache():
    _METRICS_TABLE_CACHE.clear()


def group_metrics_for(backend, group_ids: list[str], manifest: dict) -> dict[str, dict]:
    """Fetch materialized group_metrics payloads for a batch of group_ids."""
    ids = sorted({g for g in group_ids if g})
    if not ids or not has_metrics_table(backend, manifest):
        return {}
    db = pipeline.table(manifest)
    rows = backend.ch(
        f"SELECT group_id, payload FROM {db}.group_metrics FINAL WHERE group_id IN ({sql_list(ids)}) FORMAT JSONEachRow"
    )
    out = {}
    for row in rows:
        try:
            out[row["group_id"]] = json.loads(row["payload"])
        except (ValueError, KeyError, TypeError):
            continue
    return out


def summaries(backend, work_ids: list[str], manifest: dict | None = None) -> dict[str, dict]:
    """Return compact version_group_summary dicts keyed by canonical work_id.

    Uses batched indexed ClickHouse lookups. Gracefully falls back to {vdb}.groups
    when group_metrics has not been materialized yet.
    """
    keys = sorted({canonical_id(w) for w in work_ids if canonical_id(w) and canonical_id(w).startswith("W")})
    if not keys:
        return {}
    if manifest is None:
        if not pipeline.status().get("ready"):
            return {}
        manifest = pipeline.published()
    vdb = pipeline.table(manifest)
    member_rows = backend.ch(
        f"SELECT id, group_id FROM {vdb}.members FINAL WHERE id IN ({sql_list(keys)}) FORMAT JSONEachRow"
    )
    if not member_rows:
        return {}
    wid_to_gid = {r["id"]: r["group_id"] for r in member_rows}
    gids = sorted(set(wid_to_gid.values()))
    metrics_map = group_metrics_for(backend, gids, manifest)
    missing_gids = [g for g in gids if g not in metrics_map]
    groups_map = {}
    if missing_gids:
        grows = backend.ch(
            f"SELECT id, payload FROM {vdb}.groups FINAL WHERE id IN ({sql_list(missing_gids)}) FORMAT JSONEachRow"
        )
        for r in grows:
            groups_map[r["id"]] = json.loads(r["payload"])

    out = {}
    for wid, gid in wid_to_gid.items():
        if gid in metrics_map:
            m = metrics_map[gid]
            gc = m.get("group_cited_by_count")
            gg = m.get("group_cited_by_groups")
            reduction = (int(gc) - int(gg)) if (gc is not None and gg is not None) else None
            out[wid] = {
                "group_id": gid,
                "state": "matched",
                "relation_type": "version_group",
                "relationship_release": manifest["release"],
                "members": m.get("members") or [],
                "preferred_openalex_id": m.get("preferred_openalex_id"),
                "original_preferred_openalex_id": m.get("original_preferred_openalex_id"),
                "versions_count": m.get("versions_count"),
                "group_cited_by_count": gc,
                "group_cited_by_groups": gg,
                "citing_dedup_reduction": reduction,
                "group_referenced_works_count": m.get("group_referenced_works_count"),
                "automatic_display_allowed": m.get("automatic_display_allowed", True),
                "metrics_ready": True,
            }
        elif gid in groups_map:
            g = groups_map[gid]
            members = g.get("members") or []
            out[wid] = {
                "group_id": gid,
                "state": "matched",
                "relation_type": "version_group",
                "relationship_release": manifest["release"],
                "members": members,
                "preferred_openalex_id": g.get("preferred_openalex_id"),
                "original_preferred_openalex_id": g.get("preferred_openalex_id"),
                "versions_count": len(members),
                "group_cited_by_count": None,
                "group_cited_by_groups": None,
                "citing_dedup_reduction": None,
                "group_referenced_works_count": None,
                "automatic_display_allowed": g.get("automatic_display_allowed", True),
                "metrics_ready": False,
            }
    return out


def citation_counts_summaries(backend, docs: dict[str, dict], summary_map: dict[str, dict] | None = None, manifest: dict | None = None) -> dict[str, dict]:
    """Build compact citation_counts_summary dicts keyed by canonical work_id."""
    if summary_map is None:
        summary_map = summaries(backend, list(docs), manifest=manifest)
    from . import work_dedup_metrics
    ungrouped_ids = [wid for wid in docs if wid not in summary_map]
    dedup_map = work_dedup_metrics.lookup(backend, ungrouped_ids, manifest=manifest) if ungrouped_ids else {}
    out = {}
    for wid, rec in docs.items():
        s = summary_map.get(wid)
        rec_cites = rec.get("cited_by_count")
        if s:
            out[wid] = {
                "cited_by_count": rec_cites,
                "group_id": s.get("group_id"),
                "group_cited_by_count": s.get("group_cited_by_count"),
                "group_cited_by_groups": s.get("group_cited_by_groups"),
                "dedup_cited_by_groups": s.get("group_cited_by_groups"),
                "citing_dedup_reduction": s.get("citing_dedup_reduction"),
                "group_referenced_works_count": s.get("group_referenced_works_count"),
                "metrics_ready": bool(s.get("metrics_ready")),
            }
        else:
            d = dedup_map.get(wid)
            out[wid] = {
                "cited_by_count": rec_cites,
                "group_id": None,
                "group_cited_by_count": d["local_cited_by_count"] if d else rec_cites,
                "group_cited_by_groups": d["dedup_cited_by_groups"] if d else rec_cites,
                "dedup_cited_by_groups": d["dedup_cited_by_groups"] if d else rec_cites,
                "citing_dedup_reduction": d["citing_dedup_reduction"] if d else 0,
                "group_referenced_works_count": len(rec.get("referenced_works") or []),
                "metrics_ready": bool(d),
            }
    return out


def group_members(backend, work_id: str, manifest: dict | None = None) -> tuple[str | None, list[str], dict | None]:
    """Resolve (group_id, member_work_ids, metrics_dict) for a single work_id."""
    key = canonical_id(work_id)
    if not key or not key.startswith("W"):
        return None, [work_id], None
    if manifest is None:
        if not pipeline.status().get("ready"):
            return None, [key], None
        manifest = pipeline.published()
    vdb = pipeline.table(manifest)
    rows = backend.ch(
        f"SELECT group_id FROM {vdb}.members FINAL WHERE id={sql_string(key)} FORMAT JSONEachRow"
    )
    if not rows:
        return None, [key], None
    gid = rows[0]["group_id"]
    metrics = group_metrics_for(backend, [gid], manifest).get(gid)
    if metrics and metrics.get("members"):
        return gid, list(metrics["members"]), metrics
    grows = backend.ch(
        f"SELECT payload FROM {vdb}.groups FINAL WHERE id={sql_string(gid)} FORMAT JSONEachRow"
    )
    if not grows:
        return gid, [key], metrics
    payload = json.loads(grows[0]["payload"])
    return gid, list(payload.get("members") or [key]), metrics


def fold_work_results(backend, gen: str, records: list[dict], manifest: dict | None = None) -> tuple[list[dict], int]:
    """Collapse duplicate version-group members within a result page to their preferred work.

    Returns (folded_records, collapsed_count). Each matched record receives a
    `version_group_summary` field; unmatched records are kept as-is.
    """
    if not records:
        return records, 0
    wids = [canonical_id(r.get("id")) for r in records]
    summary_map = summaries(backend, [w for w in wids if w], manifest=manifest)
    if not summary_map:
        return records, 0

    needed_preferred = set()
    by_id = {canonical_id(r.get("id")): r for r in records if canonical_id(r.get("id"))}
    for wid in wids:
        s = summary_map.get(wid)
        if s and s.get("preferred_openalex_id") and s["preferred_openalex_id"] not in by_id:
            needed_preferred.add(s["preferred_openalex_id"])
    extra_docs = backend.details(gen, "works", sorted(needed_preferred)) if needed_preferred else {}

    seen_groups = set()
    folded = []
    collapsed = 0
    for rec in records:
        wid = canonical_id(rec.get("id"))
        s = summary_map.get(wid)
        if not s:
            folded.append(rec)
            continue
        gid = s["group_id"]
        if gid in seen_groups:
            collapsed += 1
            continue
        seen_groups.add(gid)
        pref = s.get("preferred_openalex_id")
        chosen = by_id.get(pref) or extra_docs.get(pref) or rec
        enriched = dict(chosen)
        if "relevance_score" in rec and "relevance_score" not in enriched:
            enriched["relevance_score"] = rec["relevance_score"]
        enriched["version_group_summary"] = s
        folded.append(enriched)
    return folded, collapsed


def ensure_metrics_table(backend, manifest: dict):
    vdb = pipeline.table(manifest)
    backend.ch(
        f"CREATE TABLE IF NOT EXISTS {vdb}.group_metrics (group_id String, payload String) "
        f"ENGINE=ReplacingMergeTree ORDER BY group_id"
    )
    _METRICS_TABLE_CACHE[manifest["release"]] = True


def build_group_metrics(backend, release: str | None = None, batch_size: int = 2000, max_batches: int | None = None) -> dict:
    """Build or resume materialized version_group_metrics in ClickHouse for a published release.

    Computes exact deduplicated incoming citation counts (`COUNT(DISTINCT citing)`),
    citing-group deduplicated counts, deduplicated outgoing reference counts, and
    refined preferred_openalex_id selections in resumable batches.
    """
    manifest = pipeline.published(release) if release else pipeline.published()
    vdb = pipeline.table(manifest)
    gen = manifest["generation"]
    gdb = database(gen)
    ensure_metrics_table(backend, manifest)

    progress_path = ROOT / "var/versions" / manifest["release"] / "group-metrics-progress.json"
    progress = {}
    if progress_path.exists():
        progress = json.loads(progress_path.read_text())
    after = progress.get("after_group_id", "")
    processed = int(progress.get("processed_groups", 0))
    preferred_changed_total = int(progress.get("preferred_changed", 0))
    batches_done = 0
    started = time.time()

    while True:
        if max_batches is not None and batches_done >= max_batches:
            break
        grows = backend.ch(
            f"SELECT id, payload FROM {vdb}.groups FINAL WHERE id>{sql_string(after)} "
            f"ORDER BY id LIMIT {int(batch_size)} FORMAT JSONEachRow"
        )
        if not grows:
            progress.update(
                release=manifest["release"],
                generation=gen,
                state="complete",
                after_group_id=after,
                processed_groups=processed,
                preferred_changed=preferred_changed_total,
                updated=time.time(),
            )
            atomic_json(progress_path, progress)
            break

        parsed = [(r["id"], json.loads(r["payload"])) for r in grows]
        all_members = sorted({m for _, p in parsed for m in (p.get("members") or []) if m})
        member_nums = {m: numeric_id(m) for m in all_members if m.startswith("W") and m[1:].isdigit()}
        num_to_wid = {n: m for m, n in member_nums.items()}
        docs = backend.details(gen, "works", all_members)

        # Fetch deduplicated incoming citations for all members in this batch.
        cited_to_citers: dict[str, set[int]] = {m: set() for m in all_members}
        all_citers: set[int] = set()
        if member_nums:
            num_csv = ",".join(str(n) for n in sorted(member_nums.values()))
            in_rows = backend.ch(
                f"SELECT cited, citing FROM {gdb}.references_in FINAL WHERE cited IN ({num_csv}) FORMAT JSONEachRow"
            )
            for r in in_rows:
                c_wid = num_to_wid.get(int(r["cited"]))
                if c_wid is not None:
                    citing_num = int(r["citing"])
                    cited_to_citers[c_wid].add(citing_num)
                    all_citers.add(citing_num)

        # Map citing works to their version group IDs so citing-group dedup is exact.
        citer_group_map: dict[int, str] = {}
        if all_citers:
            citer_wids = [f"W{n}" for n in sorted(all_citers)]
            for idx in range(0, len(citer_wids), 10000):
                chunk = citer_wids[idx:idx + 10000]
                mrows = backend.ch(
                    f"SELECT id, group_id FROM {vdb}.members FINAL WHERE id IN ({sql_list(chunk)}) FORMAT JSONEachRow"
                )
                for r in mrows:
                    citer_group_map[numeric_id(r["id"])] = r["group_id"]

        # Fetch deduplicated outgoing references for all members in this batch.
        citing_to_refs: dict[str, set[int]] = {m: set() for m in all_members}
        if member_nums:
            num_csv = ",".join(str(n) for n in sorted(member_nums.values()))
            out_rows = backend.ch(
                f"SELECT citing, cited FROM {gdb}.references_out FINAL WHERE citing IN ({num_csv}) FORMAT JSONEachRow"
            )
            for r in out_rows:
                w = num_to_wid.get(int(r["citing"]))
                if w is not None:
                    citing_to_refs[w].add(int(r["cited"]))

        insert_rows = []
        for gid, gpayload in parsed:
            members = list(gpayload.get("members") or [])
            orig_pref = gpayload.get("preferred_openalex_id")
            pref, pref_reason = choose_preferred(members, docs, original_preferred=orig_pref)
            if pref != orig_pref:
                preferred_changed_total += 1

            unique_citers: set[int] = set()
            unique_refs: set[int] = set()
            raw_cites = []
            member_diag = {}
            for m in members:
                unique_citers.update(cited_to_citers.get(m, ()))
                unique_refs.update(citing_to_refs.get(m, ()))
                rec = docs.get(m)
                if rec is not None:
                    raw_cites.append(int(rec.get("cited_by_count") or 0))
                    member_diag[m] = work_diagnostics(rec)

            citing_group_keys = {citer_group_map.get(c, f"W{c}") for c in unique_citers}
            metric_payload = {
                "group_id": gid,
                "members": members,
                "versions_count": len(members),
                "preferred_openalex_id": pref,
                "original_preferred_openalex_id": orig_pref,
                "preferred_reason": pref_reason,
                "automatic_display_allowed": bool(gpayload.get("automatic_display_allowed", True)),
                "group_cited_by_count": len(unique_citers),
                "group_cited_by_groups": len(citing_group_keys),
                "raw_cited_by_count_sum": sum(raw_cites),
                "raw_cited_by_count_max": max(raw_cites) if raw_cites else 0,
                "group_referenced_works_count": len(unique_refs),
                "member_diagnostics": member_diag,
            }
            insert_rows.append({"group_id": gid, "payload": json.dumps(metric_payload, separators=(",", ":"))})

        backend.ch(
            f"INSERT INTO {vdb}.group_metrics FORMAT JSONEachRow",
            b"".join(orjson.dumps(r) + b"\n" for r in insert_rows),
        )
        after = parsed[-1][0]
        processed += len(parsed)
        batches_done += 1
        progress.update(
            release=manifest["release"],
            generation=gen,
            state="running",
            after_group_id=after,
            processed_groups=processed,
            preferred_changed=preferred_changed_total,
            elapsed_seconds=round(time.time() - started, 2),
            updated=time.time(),
        )
        atomic_json(progress_path, progress)

    return progress
