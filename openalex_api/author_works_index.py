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
    if not clauses:
        return None
    subqueries = [
        f"id IN (SELECT work_id FROM {db}.author_works_index WHERE {c})"
        for c in clauses
    ]
    return " AND ".join(subqueries)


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
