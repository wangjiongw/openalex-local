# Permanent Incremental Overlay (`v0.9.0`)

[中文](OVERLAY.zh-CN.md) · [Documentation](INDEX.md) · [API Reference](API-REFERENCE.md)

The optional permanent incremental Overlay lets an operator keep an imported
OpenAlex snapshot generation (`oa_full_<generation>`) and its sealed Manticore
search segments strictly frozen and read-only while accepting continuous
post-snapshot metadata deltas and sidecar enrichments from an upstream collector
(such as `lithub`).

## 1. Architecture and isolation invariants

- **Frozen base untouched:** Existing `oa_full_*` ClickHouse tables, `oa_mc_*`
  Manticore segments, `projection-compatibility.json`, and historical export
  plans are never modified or rebuilt.
- **Independent ClickHouse database (`oa_overlay`):** Stores `overlay_works`,
  `overlay_identifiers`, `overlay_id_aliases`, `overlay_lithub_enrichment`,
  `overlay_suppressed_base_ids`, `overlay_batches`, and `overlay_watermarks`
  using `ReplacingMergeTree(updated_seq)` (plus `MergeTree` for audit receipts).
- **Single-query multi-table Manticore merge (`oa_overlay_works_rt`):** Uses the
  same physical layout (`native_v2` or `legacy`) as the active search build,
  assigning deterministic high-bit document IDs in `[2^60, 2^61)` so they never
  collide with OpenAlex numeric base work IDs (`< 2^50`). When an overlay record
  supersedes a base `W<n>`, `n` is recorded in `overlay_suppressed_base_ids` and
  excluded from base segments via `must_not` during unified queries, preserving
  exact totals, global BM25 ranking, and native scroll cursors.
- **Zero-copy sidecar enrichments:** `lithub_enrichment` records (discipline
  tags, corpus/fulltext availability, overview/summary flags, release buckets)
  write only to `oa_overlay.overlay_lithub_enrichment` and do not duplicate
  Manticore documents.

## 2. Explicit non-OpenAlex IDs and `OVL -> W` promotion

- Records carrying an authoritative OpenAlex ID (`W...`) keep that ID verbatim.
- Records without an OpenAlex ID yet (for example newly published Crossref DOIs
  or recent arXiv / preprint deltas) receive deterministic explicit identifiers:
  `OVL:doi:<normalized_doi>` or `OVL:arxiv:<base_arxiv_id>`. Fake `W` IDs are
  never fabricated.
- When a subsequent batch provides an authoritative `W...` for the same DOI or
  arXiv ID, the single-writer worker automatically merges missing fields,
  tombstones the superseded `OVL:...` row, deletes its old Manticore document,
  and writes `OVL:... -> W...` into `overlay_id_aliases`. Existing links and
  lookups on the old `OVL:...` ID transparently resolve to `W...`.

## 3. Fail-Closed authentication and configuration

Overlay ingestion is **disabled by default** and enforces independent
**Fail-Closed `X-Ingest-Key` authentication** regardless of `auth_required`!
Even when an internal deployment sets `auth_required: false` for read routes,
all `/v1/overlay/*` write and batch-status routes return:

- `HTTP 503` when `overlay.enabled` is `false` or `overlay.ingest_api_keys` is empty;
- `HTTP 401` when `X-Ingest-Key` is missing or invalid;
- `HTTP 202` when accepted into the immutable job queue (`var/overlay/jobs/<job_id>/`).

Configure the local workspace `config/local.json` (mode `0600`, never committed):

```json
{
  "overlay": {
    "enabled": true,
    "ingest_api_keys": ["<256-bit-random-secret>"],
    "allowed_handoff_roots": ["/path/to/handoff/root"],
    "database": "oa_overlay",
    "manticore_table": "oa_overlay_works_rt"
  }
}
```

Manifest ingestion validates that `manifest_path` and its referenced
`records_file` resolve strictly inside `allowed_handoff_roots` with no symlink
escape or path traversal, and verifies both manifest and records SHA-256 digests.
Records files may be `.jsonl.zst`, `.jsonl.gz`, or `.jsonl`.

## 4. HTTP endpoints

| Method | Route | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/v1/overlay/batches` | `X-Ingest-Key` | Enqueue an allowlisted `HANDOFF_MANIFEST.json` (`batch_kind`: `meta_delta` or `lithub_enrichment`, `expected_sha256`, `idempotency_key`) → `202` |
| `POST` | `/v1/overlay/records` | `X-Ingest-Key` | Enqueue `1..200` inline JSON records (capped by the `1 MiB` POST limit) → `202` |
| `GET` | `/v1/overlay/batches/{job_id}` | `X-Ingest-Key` | Poll job state (`queued`, `running`, `committed`, `failed`) and counters |
| `POST` | `/v1/overlay/compact` | `X-Ingest-Key` | Enqueue `OPTIMIZE TABLE ... FINAL` + Manticore `FLUSH RAMCHUNK` / `OPTIMIZE` → `202` |
| `GET` | `/v1/overlay/status` | Standard read auth | Public/read status: readiness, counts, per-source watermarks, worker state |

## 5. Query visibility and `lithub_enrichment`

- **Merged by default:** Once Overlay has committed works, `/works`, `/v1/works`,
  `/v1/works/lookup` (now including `scheme=arxiv`), `/v1/works/batch`,
  `/v1/works/{id}`, `/works/{id}`, and `/v1/arxiv/lookup` (overlay fallback)
  include Overlay works automatically.
- **Pure frozen baseline opt-out:** Pass `?include_overlay=false` on work
  search/detail/lookup routes (or `?search_scope=metadata` on `/works`) to query
  only the frozen snapshot baseline.
- **Overlay-only delta query & stream:** Pass `?overlay_only=true` on `/v1/works`
  or `/works` to query only `oa_overlay_works_rt` (when text/filter predicates are
  given) or browse recent active additions directly from `oa_overlay.overlay_works`.
  `overlay_only=true` cannot be combined with `include_overlay=false`.
- **Pure default OpenAlex JSON:** `lithub_enrichment` is a virtual field in
  `VIRTUAL_WORK_FIELDS`. Default work JSON responses remain unchanged; opt in
  with `?select=id,title,lithub_enrichment` or `?include_lithub=true`.

## 6. Single-writer worker, offline CLI and rollback

Start the managed single-writer service (shares `var/run/overlay-writer.lock`):

```bash
./oa start overlay-worker
./oa overlay-status
```

Equivalent offline CLI commands (mutually exclusive with `overlay-worker` via
`overlay-writer.lock`):

```bash
./oa overlay-ingest --manifest /path/to/HANDOFF_MANIFEST.json
./oa overlay-compact
./oa overlay-status
```

**Rollback:** Because `oa_overlay` and `oa_overlay_works_rt` are completely
isolated from `oa_full_*` and `oa_mc_*`, rolling back software to an earlier
release (e.g. `v0.8.2`) requires only stopping `overlay-worker`, switching the
runtime pointer, and restarting `monitor`, `api`, and `export-worker` with zero
ClickHouse or Manticore restarts.
