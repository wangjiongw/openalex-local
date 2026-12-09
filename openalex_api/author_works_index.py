"""Resumable ClickHouse author_works_index for fast metadata-scope author queries.

Allows `/works?search_scope=metadata&filter=authorships.author.id:A...` (and ORCID)
to resolve an author's full-corpus works across all 492M imported works in milliseconds
instead of scanning the full `entities` table.
"""
import json
import time

from .backend import database, sql_list, sql_string
from .config import ROOT, atomic_json, generation_path
from .model import canonical_id

_READY_CACHE: dict[str, bool] = {}


def progress_path(g: str):
    return generation_path(g) / "author-works-index-progress.json"


def is_ready(backend, g: str) -> bool:
    """Return True when author_works_index has completed building for generation `g`."""
    if _READY_CACHE.get(g):
        return True
    p = progress_path(g)
    if not p.exists():
        return False
    try:
        data = json.loads(p.read_text())
        if data.get("state") == "complete":
            _READY_CACHE[g] = True
            return True
    except (ValueError, OSError):
        return False
    return False


def clear_cache():
    _READY_CACHE.clear()


def ensure_table(backend, g: str):
    db = database(g)
    backend.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.author_works_index (
            author_id String,
            orcid LowCardinality(String),
            work_id String,
            publication_year UInt16,
            cited_by_count UInt32,
            work_type LowCardinality(String),
            is_retracted UInt8,
            is_paratext UInt8,
            INDEX orcid_bf orcid TYPE bloom_filter GRANULARITY 4
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (author_id, cited_by_count, publication_year, work_id)"""
    )


def _normalize_orcid(value: str) -> str:
    return value.strip().rstrip("/").split("/")[-1].lower()


def prefilter_sql(g: str, filters: list[tuple[str, str]]) -> str | None:
    """Build a fast `id IN (SELECT work_id FROM ...)` SQL prefilter for positive author/ORCID filters."""
    db = database(g)
    clauses = _author_clauses(filters)
    if not clauses:
        return None
    subqueries = [
        f"id IN (SELECT work_id FROM {db}.author_works_index WHERE {c})"
        for c in clauses
    ]
    return " AND ".join(subqueries)


def _author_clauses(filters: list[tuple[str, str]]) -> list[str]:
    clauses = []
    for key, raw_value in filters:
        if not raw_value or raw_value.startswith("!") or raw_value in ("null", "!null"):
            continue
        if key == "authorships.author.id":
            ids = [canonical_id(v) for v in raw_value.split("|") if canonical_id(v)]
            if ids:
                clauses.append(f"author_id IN {sql_list(ids)}")
        elif key == "authorships.author.orcid":
            orcids = [_normalize_orcid(v) for v in raw_value.split("|") if v.strip()]
            if orcids:
                clauses.append(f"orcid IN {sql_list(orcids)}")
    return clauses


def resolve_work_ids(backend, g: str, filters: list[tuple[str, str]], limit: int = 50001) -> list[str] | None:
    """Resolve matching work_ids from author_works_index for positive author/ORCID filters."""
    clauses = _author_clauses(filters)
    if not clauses:
        return None
    db = database(g)
    if len(clauses) == 1:
        rows = backend.ch(
            f"SELECT DISTINCT work_id FROM {db}.author_works_index WHERE {clauses[0]} LIMIT {int(limit)} FORMAT JSONEachRow"
        )
        return [r["work_id"] for r in rows]
    sets = []
    for c in clauses:
        rows = backend.ch(
            f"SELECT DISTINCT work_id FROM {db}.author_works_index WHERE {c} LIMIT {int(limit)} FORMAT JSONEachRow"
        )
        sets.append({r["work_id"] for r in rows})
    return sorted(set.intersection(*sets)) if sets else []


GROUP_SORTS = frozenset({
    "group_cited_by_groups:desc",
    "group_cited_by_groups:asc",
    "group_cited_by_count:desc",
    "group_cited_by_count:asc",
    "dedup_cited_by_groups:desc",
    "dedup_cited_by_groups:asc",
})


def can_fast_execute(filters: list[tuple[str, str]], sort: str | None, group, sample, cursor) -> bool:
    """Return True when author_works_index alone can satisfy filtering, counting, and sorting."""
    if group or sample or cursor:
        return False
    if not _author_clauses(filters):
        return False
    allowed_keys = {"authorships.author.id", "authorships.author.orcid"}
    for key, raw_value in filters:
        if key not in allowed_keys or not raw_value or raw_value.startswith("!") or raw_value in ("null", "!null"):
            return False
    allowed_sorts = {
        "id:asc", "id:desc",
        "cited_by_count:desc", "cited_by_count:asc",
        "publication_year:desc", "publication_year:asc",
    } | GROUP_SORTS
    if sort and sort not in allowed_sorts:
        return False
    return True


def fast_page(
    backend,
    g: str,
    filters: list[tuple[str, str]],
    sort: str | None,
    page: int,
    per_page: int,
    fold_versions: bool = False,
) -> tuple[int, list[str], int]:
    """Return (total_count, page_work_ids, collapsed_duplicates) directly from ClickHouse.

    When `fold_versions=True` or `sort` is a group-citation sort, joins `work_group_rank`
    and `work_dedup_citations` so folding and ranking happen globally across all of the
    author's works before slicing `per_page` (zero Top-N truncation).
    """
    clauses = _author_clauses(filters)
    db = database(g)
    where = clauses[0] if len(clauses) == 1 else " AND ".join(
        f"work_id IN (SELECT work_id FROM {db}.author_works_index WHERE {c})" for c in clauses
    )
    offset = max(0, (int(page) - 1) * int(per_page))
    need_group_rank = fold_versions or (sort in GROUP_SORTS)
    if not need_group_rank:
        order_map = {
            None: "work_id ASC",
            "id:asc": "work_id ASC",
            "id:desc": "work_id DESC",
            "cited_by_count:desc": "cites DESC, work_id ASC",
            "cited_by_count:asc": "cites ASC, work_id ASC",
            "publication_year:desc": "pub_year DESC, work_id ASC",
            "publication_year:asc": "pub_year ASC, work_id ASC",
        }
        order_sql = order_map[sort]
        total = int(
            backend.ch(
                f"SELECT uniqExact(work_id) n FROM {db}.author_works_index WHERE {where} FORMAT JSONEachRow"
            )[0]["n"]
        )
        if total == 0:
            return 0, [], 0
        rows = backend.ch(
            f"SELECT work_id, max(cited_by_count) cites, max(publication_year) pub_year "
            f"FROM {db}.author_works_index WHERE {where} "
            f"GROUP BY work_id ORDER BY {order_sql} LIMIT {int(per_page)} OFFSET {offset} FORMAT JSONEachRow"
        )
        return total, [r["work_id"] for r in rows], 0

    from . import versions_reader as vpipeline
    from . import work_dedup_metrics

    manifest = vpipeline.published() if vpipeline.status().get("ready") else None
    vdb = vpipeline.table(manifest) if manifest else None
    has_rank = bool(
        manifest and (ROOT / "var/versions" / manifest["release"] / "work-group-rank-progress.json").exists()
    )
    has_dedup = bool(manifest and work_dedup_metrics.is_ready(manifest["release"]))
    if not has_rank or not vdb:
        # Fallback to plain fast_page if work_group_rank is not built yet.
        fallback_sort = "cited_by_count:desc" if sort in GROUP_SORTS else sort
        return fast_page(backend, g, filters, fallback_sort, page, per_page, fold_versions=False)

    dedup_join = (
        f"LEFT JOIN {vdb}.work_dedup_citations AS d ON toUInt64OrZero(substring(a.work_id, 2)) = d.work_id"
        if has_dedup
        else ""
    )
    dedup_expr = (
        "if(r.group_id != '', r.group_cited_by_groups, if(d.work_id > 0, d.dedup_cited_by_groups, a.cited_by_count))"
        if has_dedup
        else "if(r.group_id != '', r.group_cited_by_groups, a.cited_by_count)"
    )
    group_key = "if(r.group_id != '', r.group_id, a.work_id)" if fold_versions else "a.work_id"
    canonical_expr = (
        "any(if(r.preferred_work_id != '', r.preferred_work_id, a.work_id))"
        if fold_versions
        else "a.work_id"
    )
    order_map = {
        None: "canonical_id ASC",
        "id:asc": "canonical_id ASC",
        "id:desc": "canonical_id DESC",
        "cited_by_count:desc": "cites DESC, canonical_id ASC",
        "cited_by_count:asc": "cites ASC, canonical_id ASC",
        "publication_year:desc": "pub_year DESC, canonical_id ASC",
        "publication_year:asc": "pub_year ASC, canonical_id ASC",
        "group_cited_by_groups:desc": "g_cites_groups DESC, canonical_id ASC",
        "group_cited_by_groups:asc": "g_cites_groups ASC, canonical_id ASC",
        "dedup_cited_by_groups:desc": "g_cites_groups DESC, canonical_id ASC",
        "dedup_cited_by_groups:asc": "g_cites_groups ASC, canonical_id ASC",
        "group_cited_by_count:desc": "g_cites DESC, canonical_id ASC",
        "group_cited_by_count:asc": "g_cites ASC, canonical_id ASC",
    }
    order_sql = order_map[sort]
    counts = backend.ch(
        f"""SELECT uniqExact(a.work_id) raw_n, uniqExact({group_key}) folded_n
        FROM {db}.author_works_index AS a
        LEFT JOIN {vdb}.work_group_rank AS r ON a.work_id = r.work_id
        WHERE {where} FORMAT JSONEachRow"""
    )[0]
    raw_total = int(counts["raw_n"])
    folded_total = int(counts["folded_n"])
    if folded_total == 0:
        return 0, [], 0
    rows = backend.ch(
        f"""SELECT
            {canonical_expr} AS canonical_id,
            max(a.cited_by_count) AS cites,
            max(a.publication_year) AS pub_year,
            max(if(r.group_id != '', r.group_cited_by_count, a.cited_by_count)) AS g_cites,
            max({dedup_expr}) AS g_cites_groups
        FROM {db}.author_works_index AS a
        LEFT JOIN {vdb}.work_group_rank AS r ON a.work_id = r.work_id
        {dedup_join}
        WHERE {where}
        GROUP BY {group_key}
        ORDER BY {order_sql}
        LIMIT {int(per_page)} OFFSET {offset}
        FORMAT JSONEachRow"""
    )
    return folded_total, [r["canonical_id"] for r in rows], max(0, raw_total - folded_total)


def build(backend, g: str | None = None, chunk_size: int = 250000, max_chunks: int | None = None) -> dict:
    """Build or resume `{db}.author_works_index` via ClickHouse-native chunked INSERT...SELECT."""
    if g is None:
        from .config import active
        g = active()["generation"]
    db = database(g)
    ensure_table(backend, g)

    p = progress_path(g)
    state = json.loads(p.read_text()) if p.exists() else {}
    if state.get("state") == "complete":
        _READY_CACHE[g] = True
        return state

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
            f"SELECT id FROM {db}.entities WHERE entity='works' AND id>{sql_string(after)} "
            f"ORDER BY id LIMIT {int(chunk_size)}"
            f") FORMAT JSONEachRow"
        )
        n = int(bound_rows[0]["n"]) if bound_rows else 0
        if n == 0:
            total_rows = int(
                backend.ch(f"SELECT count() n FROM {db}.author_works_index FORMAT JSONEachRow")[0]["n"]
            )
            state.update(
                generation=g,
                state="complete",
                after_id=after,
                chunks_done=chunks_done,
                works_processed=works_processed,
                index_rows=total_rows,
                updated=time.time(),
            )
            atomic_json(p, state)
            _READY_CACHE[g] = True
            break

        hi = bound_rows[0]["hi"]
        backend.ch(
            f"""INSERT INTO {db}.author_works_index
            SELECT
                replaceRegexpOne(JSONExtractString(auth, 'author', 'id'), '^https?://openalex\\.org/', '') AS author_id,
                lower(replaceRegexpOne(JSONExtractString(auth, 'author', 'orcid'), '^https?://orcid\\.org/', '')) AS orcid,
                id AS work_id,
                toUInt16OrZero(toString(JSONExtractInt(raw, 'publication_year'))) AS publication_year,
                toUInt32(greatest(0, JSONExtractInt(raw, 'cited_by_count'))) AS cited_by_count,
                JSONExtractString(raw, 'type') AS work_type,
                toUInt8(JSONExtractBool(raw, 'is_retracted')) AS is_retracted,
                toUInt8(JSONExtractBool(raw, 'is_paratext')) AS is_paratext
            FROM {db}.entities FINAL
            ARRAY JOIN JSONExtractArrayRaw(raw, 'authorships') AS auth
            WHERE entity='works' AND id>{sql_string(after)} AND id<={sql_string(hi)}
              AND author_id != ''
            SETTINGS max_threads=4, max_memory_usage=8589934592"""
        )
        after = hi
        chunks_done += 1
        session_chunks += 1
        works_processed += n
        state.update(
            generation=g,
            state="running",
            after_id=after,
            chunks_done=chunks_done,
            works_processed=works_processed,
            elapsed_seconds=round(time.time() - started, 2),
            updated=time.time(),
        )
        atomic_json(p, state)

    return state
