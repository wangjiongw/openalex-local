# Query coverage and limits

For endpoint parameters, response fields and runnable examples, read the [API reference](API-REFERENCE.md).

## v0.9.0 permanent Overlay contract

v0.9.0 adds an optional, permanent incremental Overlay (`oa_overlay` +
`oa_overlay_works_rt`) that merges post-snapshot metadata deltas into `/works`,
`/v1/works`, `/v1/works/lookup` (including `scheme=arxiv`), `/v1/works/batch`,
`/v1/works/{id}`, `/works/{id}`, and `/v1/arxiv/lookup` fallback by default
when active, while keeping frozen `oa_full_*` and `oa_mc_*` artifacts untouched.
Pass `?include_overlay=false` (or `/works?search_scope=metadata`) to query the
frozen snapshot baseline alone, or `?overlay_only=true` on `/v1/works` and
`/works` to query or browse only post-snapshot Overlay additions. `GET /v1/works/{work_id}/citation-network`
returns a bounded read-only local citation subgraph (`focal` + ranked `references` +
ranked `citations` + internal `cross_citation` edges among neighbors, supporting
`scope=record|group` and `OVL:...` identifiers) without reindexing. Non-OpenAlex records use explicit
`OVL:doi:<doi>` / `OVL:arxiv:<arxiv_id>` identifiers and automatically promote
to `W...` with alias redirects when OpenAlex IDs arrive later. Sidecar metadata
(`lithub_enrichment`) is opt-in via `?select=...,lithub_enrichment` or
`?include_lithub=true`, keeping default work JSON pure. Write routes under
`/v1/overlay/*` enforce Fail-Closed `X-Ingest-Key` auth even when
`auth_required=false`. See [OVERLAY.md](OVERLAY.md).

## v0.8.1 stable contract

v0.8.1 preserves the v0.6.0 scope contract while adding optional derived-table capabilities
(full-corpus `author_works_index`, unified `work_dedup_citations`, `group_metrics` /
`work_group_rank`), optional `fold_versions=true` and `sort=group_cited_by_groups:desc|asc`
on `/works` and `/v1/works`, `scope=group` citation/reference queries, `POST /v1/authors/batch`,
author `institution`/`country`/`affiliation_search` filters, virtual `select` fields
(`version_group_summary`, `citation_counts_summary`, `doi_conflict`, `preprint_warning`)
across both queries and exports, `GET /metrics`, and configurable high-concurrency caching/threading.

On installations with a published Manticore work index, `/works` defaults to the
published index scope, including author and year filters. Responses identify the
scope; this does not imply all-discipline text coverage. `/v1/works` retains its
indexed contract. Exact identifier-only filters and DOI/ID details retain complete
imported metadata coverage. Metadata-only installations retain metadata listing.

Use `/works?search_scope=metadata` explicitly for full imported metadata predicates,
grouping or sampling. When `author_works_index` is materialized, positive author/ORCID
filters execute via the fast index in both queries and metadata exports. Unsupported
indexed predicates return an error instead of silently switching scope. Query exports
retain record-level stable ID ordering (rejecting `fold_versions=true`) and preserve
existing export plans and valid historical cursors.

Large version-processing queries use bounded association sets and a spilling anti
join for source selection. Automatic assessment retains durable SQLite checkpoints,
its memory guard and unchanged decision rules. Qualified rc10 relationship releases
remain readable through exact producer compatibility; no reindex or rematching is
required for this software upgrade. Counts, pagination and exports remain record-based.

[中文](API-COVERAGE.zh-CN.md) · [Documentation](INDEX.md)

The default metadata profile serves source records and citation relationships.
Text indexing is optional; Earth science is the included example.

Use `/capabilities` and `/status` on your own running API for supported filters,
indexed entities, published scopes and generation. `/docs` is the executable route
reference. An official-style route does not imply full official API parity.

| Query | Local implementation | Coverage limit |
| --- | --- | --- |
| DOI / OpenAlex ID | complete source record lookup; DOI ambiguity explicit | imported metadata, independent of text indexes |
| Title / abstract / keywords | Manticore lexical full-text fields | published work index only; first profile is broad Earth science |
| Author names in works | author-name text search and work filters | works indexed in the published scope |
| Topic / source names | separate name indexes and ID filters | only entities included in that build; unrelated entity catalogs may remain unbuilt |
| Author / institution names | optional qualified catalogs, aliases and entity-to-works links | Earth-linked authors and all imported institutions in the example; identifiers still resolve imported metadata |
| Bulk works export | query or DOI/ID list; JSONL.gz, CSV, DOI/ID lists through API/CLI/web | pinned generations/builds, shard receipts, cancel/resume; no automatic PDF download or reference-target expansion |
| Year, OA, source/topic/author IDs and combinations | indexed filters where supported; metadata routes for supported source predicates | inspect capabilities; arbitrary JSON predicates are not all indexed |
| References | outgoing snapshot `referenced_works` expanded to records | unresolved targets reported; empty source arrays are not inferred |
| Citations | reverse edges built from imported references | snapshot coverage and age limit completeness |
| Related works | snapshot `related_works` expanded to records | no new embedding or semantic-recommendation computation |
| Full record fields | preserved source JSON, plus selectable fields | missing source information remains missing |

An out-of-scope paper can still be resolved by DOI/ID and appear in references if
its metadata was imported, even if its title cannot be searched in the published
Earth index. Partial snapshots explicitly remain incomplete after publication.
Author-name search in papers is different from a separately built author entity
catalog. Preprints and published records retain their original IDs; optional validated version groups associate records without rewriting them. The optional [arXiv source](ARXIV.md) adds
unique exact DOI links, source-specific search and publication-first details.

Official online ranking, live updates, every API filter/aggregation, every entity
name index and all-discipline text search are not promised. Parquet ingestion,
live deletion/merge application and external A/D graph writing
are outside the community core release. Do not interpret a lexical text index as
an embedding index or missing references as zero true bibliographic references.

Retrieval additions and export contracts are described in [SEARCH-EXPORT.md](SEARCH-EXPORT.md). Entity names become searchable only after their added catalog is qualified and published; identifier lookup retains full imported coverage.

Small source vocabulary names can be browsed without text indexes; hierarchy selection and work navigation reuse existing work filters. See [directories](DIRECTORIES.md). Publisher/funder/award name expansion remains later M2 work.

[Version relationships](VERSIONS.md) — `/v1/works/{id}/version-group`, `/v1/version-groups/{group_id}`; `/status.version_groups`, `/capabilities.version_groups`.
