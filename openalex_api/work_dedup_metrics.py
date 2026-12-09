"""Resumable ClickHouse builder for unified citing-group-deduplicated citation counts.

Computes `local_cited_by_count`, `dedup_cited_by_groups`, and `citing_dedup_reduction`
for all Earth-scope works (both grouped and ungrouped) so downstream callers can compare
all works on a single consistent citing-deduplicated basis.
"""
import json
import time

from . import versions_reader as pipeline
from .backend import database, sql_string
from .config import ROOT, atomic_json
from .model import canonical_id, numeric_id

_READY_CACHE: dict[str, bool] = {}


def progress_path(release: str):
    return ROOT / "var/versions" / release / "work-dedup-citations-progress.json"


def is_ready(release: str) -> bool:
    if _READY_CACHE.get(release):
        return True
    p = progress_path(release)
    if not p.exists():
        return False
    try:
        if json.loads(p.read_text()).get("state") == "complete":
            _READY_CACHE[release] = True
            return True
    except (ValueError, OSError):
        return False
    return False


def ensure_tables(backend, manifest: dict):
    vdb = pipeline.table(manifest)
    backend.ch(
        f"""CREATE TABLE IF NOT EXISTS {vdb}.member_num_group (
            work_num UInt64,
            group_id String
        ) ENGINE = ReplacingMergeTree()
        ORDER BY work_num"""
    )
    backend.ch(
        f"""CREATE TABLE IF NOT EXISTS {vdb}.work_dedup_citations (
            work_id UInt64,
            local_cited_by_count UInt32,
            dedup_cited_by_groups UInt32,
            citing_dedup_reduction UInt32
        ) ENGINE = ReplacingMergeTree()
        ORDER BY work_id"""
    )
    backend.ch(
        f"""CREATE TABLE IF NOT EXISTS {vdb}.work_group_rank (
            work_id String,
            work_num UInt64,
            group_id String,
            preferred_work_id String,
            is_canonical UInt8,
            group_cited_by_count UInt32,
            group_cited_by_groups UInt32
        ) ENGINE = ReplacingMergeTree()
        ORDER BY work_id"""
    )


def build_work_group_rank(backend, release: str | None = None) -> dict:
    """Materialize lightweight `{vdb}.work_group_rank` from `members` + `group_metrics`."""
    manifest = pipeline.published(release) if release else pipeline.published()
    vdb = pipeline.table(manifest)
    ensure_tables(backend, manifest)
    t0 = time.time()
    backend.ch(f"TRUNCATE TABLE IF EXISTS {vdb}.work_group_rank")
    backend.ch(
        f"""INSERT INTO {vdb}.work_group_rank
        SELECT
            m.id AS work_id,
            toUInt64(substring(m.id, 2)) AS work_num,
            m.group_id AS group_id,
            JSONExtractString(g.payload, 'preferred_openalex_id') AS preferred_work_id,
            toUInt8(m.id = JSONExtractString(g.payload, 'preferred_openalex_id')) AS is_canonical,
            toUInt32(JSONExtractInt(g.payload, 'group_cited_by_count')) AS group_cited_by_count,
            toUInt32(JSONExtractInt(g.payload, 'group_cited_by_groups')) AS group_cited_by_groups
        FROM {vdb}.members AS m FINAL
        INNER JOIN {vdb}.group_metrics AS g FINAL ON m.group_id = g.group_id
        WHERE startsWith(m.id, 'W')
        SETTINGS max_threads=4, max_memory_usage=8589934592"""
    )
    rows = int(backend.ch(f"SELECT count() n FROM {vdb}.work_group_rank FORMAT JSONEachRow")[0]["n"])
    res = {
        "release": manifest["release"],
        "state": "complete",
        "rows": rows,
        "elapsed_seconds": round(time.time() - t0, 2),
        "updated": time.time(),
    }
    atomic_json(ROOT / "var/versions" / manifest["release"] / "work-group-rank-progress.json", res)
    return res


def lookup(backend, work_ids: list[str], manifest: dict | None = None) -> dict[str, dict]:
    """Batch-lookup unified dedup_cited_by_groups for canonical work IDs."""
    if manifest is None:
        if not pipeline.status().get("ready"):
            return {}
        manifest = pipeline.published()
    if not is_ready(manifest["release"]):
        return {}
    nums = sorted({numeric_id(w) for w in work_ids if canonical_id(w) and canonical_id(w).startswith("W") and numeric_id(w)})
    if not nums:
        return {}
    vdb = pipeline.table(manifest)
    num_csv = ",".join(str(n) for n in nums)
    rows = backend.ch(
        f"SELECT work_id, local_cited_by_count, dedup_cited_by_groups, citing_dedup_reduction "
        f"FROM {vdb}.work_dedup_citations FINAL WHERE work_id IN ({num_csv}) FORMAT JSONEachRow"
    )
    return {
        f"W{int(r['work_id'])}": {
            "local_cited_by_count": int(r["local_cited_by_count"]),
            "dedup_cited_by_groups": int(r["dedup_cited_by_groups"]),
            "citing_dedup_reduction": int(r["citing_dedup_reduction"]),
        }
        for r in rows
    }


def build(backend, release: str | None = None, chunk_size: int = 500000, max_chunks: int | None = None) -> dict:
    """Build or resume `{vdb}.work_dedup_citations` across all works in `{vdb}.coverage`."""
    manifest = pipeline.published(release) if release else pipeline.published()
    rel = manifest["release"]
    vdb = pipeline.table(manifest)
    gdb = database(manifest["generation"])
    ensure_tables(backend, manifest)

    p = progress_path(rel)
    state = json.loads(p.read_text()) if p.exists() else {}
    if state.get("state") == "complete":
        _READY_CACHE[rel] = True
        return state

    if not state.get("member_num_group_built"):
        backend.ch(f"TRUNCATE TABLE IF EXISTS {vdb}.member_num_group")
        backend.ch(
            f"""INSERT INTO {vdb}.member_num_group
            SELECT toUInt64(substring(id, 2)) AS work_num, group_id
            FROM {vdb}.members FINAL
            WHERE startsWith(id, 'W')"""
        )
        mcount = int(backend.ch(f"SELECT count() n FROM {vdb}.member_num_group FORMAT JSONEachRow")[0]["n"])
        state.update(
            release=rel,
            generation=manifest["generation"],
            member_num_group_built=True,
            member_num_group_rows=mcount,
            updated=time.time(),
        )
        atomic_json(p, state)

    after = state.get("after_id", "")
    chunks_done = int(state.get("chunks_done", 0))
    works_processed = int(state.get("works_processed", 0))
    started = time.time()
    session_chunks = 0

    while True:
        if max_chunks is not None and session_chunks >= max_chunks:
            break
        bound_rows = backend.ch(
            f"SELECT max(id) hi, count() n FROM ("
            f"SELECT id FROM {vdb}.coverage WHERE id>{sql_string(after)} ORDER BY id LIMIT {int(chunk_size)}"
            f") FORMAT JSONEachRow"
        )
        n = int(bound_rows[0]["n"]) if bound_rows else 0
        if n == 0:
            total_rows = int(
                backend.ch(f"SELECT count() n FROM {vdb}.work_dedup_citations FORMAT JSONEachRow")[0]["n"]
            )
            state.update(
                release=rel,
                generation=manifest["generation"],
                state="complete",
                after_id=after,
                chunks_done=chunks_done,
                works_processed=works_processed,
                indexed_cited_works=total_rows,
                updated=time.time(),
            )
            atomic_json(p, state)
            _READY_CACHE[rel] = True
            break

        hi = bound_rows[0]["hi"]
        backend.ch(
            f"""INSERT INTO {vdb}.work_dedup_citations
            SELECT
                r.cited AS work_id,
                toUInt32(uniqExact(r.citing)) AS local_cited_by_count,
                toUInt32(uniqExact(if(m.group_id != '', m.group_id, toString(r.citing)))) AS dedup_cited_by_groups,
                toUInt32(uniqExact(r.citing) - uniqExact(if(m.group_id != '', m.group_id, toString(r.citing)))) AS citing_dedup_reduction
            FROM {gdb}.references_in AS r
            LEFT JOIN {vdb}.member_num_group AS m ON r.citing = m.work_num
            WHERE r.cited IN (
                SELECT toUInt64(substring(id, 2)) FROM {vdb}.coverage
                WHERE id>{sql_string(after)} AND id<={sql_string(hi)}
            )
            GROUP BY r.cited
            SETTINGS max_threads=4, max_memory_usage=8589934592"""
        )
        after = hi
        chunks_done += 1
        session_chunks += 1
        works_processed += n
        state.update(
            release=rel,
            generation=manifest["generation"],
            state="running",
            after_id=after,
            chunks_done=chunks_done,
            works_processed=works_processed,
            elapsed_seconds=round(time.time() - started, 2),
            updated=time.time(),
        )
        atomic_json(p, state)

    return state
