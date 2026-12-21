# Changelog

[中文](CHANGELOG.zh-CN.md) · [Documentation](docs/INDEX.md)

## Version Comparison (`v0.1.0` → `v1.0.0`)

| Version | Milestone Focus | Data / Index Scope | Version Merging & Citations | Key API / Retrieval Highlights |
| --- | --- | --- | --- | --- |
| **v1.0.0** | Stable community wrap-up: Citation Network, `overlay_only` & 5-workspace UI | Reuses frozen `oa_full_*`, sealed `oa_mc_*`, derived tables & `oa_overlay` (zero rebuild) | Read-only bounded citation lineage subgraph (`record`/`group`, internal cross-citations) | `GET /v1/works/{work_id}/citation-network`, `overlay_only=true`, 5-workspace strict-CSP Web UI (dual theme, SVG lineage graph, configurable `ui` branding & companion portal link, readable Overlay watermarks) |
| **v0.9.0** | Permanent compactable incremental Overlay & closed-loop ingest | Frozen `oa_full_*` + sealed `oa_mc_*` untouched; independent `oa_overlay` + `oa_overlay_works_rt` (high-bit docids `>= 2^60`) | Explicit `OVL:doi:`/`OVL:arxiv:` IDs, automatic `OVL -> W` promotion & alias redirects, base-ID suppression without duplicates | Fail-Closed `X-Ingest-Key` async `/v1/overlay/{batches,records,compact,status}`, managed `overlay-worker` + CLI, `scheme=arxiv`, opt-in `lithub_enrichment` virtual field, `?include_overlay=false`, Web UI Overlay/ESKS/fulltext badges |
| **v0.8.2** | Scholarly Web UI & Research Workbench upgrade | Reuses v0.8.0/v0.8.1 metadata, Manticore & derived tables (zero rebuild) | Citation copy bar, pure-SVG `counts_by_year` sparkline, on-demand `/citation-counts`, Author Workspace Top-10 folding | Native ES Modules (`app.js`/`ui_format.js`/`ui_state.js`/`ui_tools.js`), active filter chips, rich entity autocomplete, inline abstract preview, Batch Lookup / Reference Matcher / Basket & History / `/metrics` Workbench drawer |
| **v0.8.1** | Ops hardening, Agent concurrency & v0.8 polish | Reuses v0.8.0 metadata, Manticore & derived tables (zero rebuild) | Export virtual enrichment, Web UI folding/`scope=group`/diagnostics | `cached_config` + manifest/LRU hot cache, configurable `manticore_broad_threads`, `per_worker_concurrency`, `GET /metrics`, safe `disk-emergency`, stateless auto-restart, `oa index`/`oa config audit`/`oa state prune` |
| **v0.8.0** | Search folding & full-corpus author fast path | 492M `author_works_index` + 76.85M unified `work_dedup_citations` + 2.23M `work_group_rank` | `search_folding=true`, global author folding, `group_cited_by_groups:desc` sort, unified citing-group dedup | Eliminates cross-disciplinary 504 timeouts (`<0.3s`), eliminates Top-N preprint truncation & 20% citation inversion |
| **v0.7.x** (`0.7.0`–`0.7.3`) | Derived version-group metrics & batch ergonomics | Materialized `group_metrics` (1.11M groups), `author_works_index`, `work_dedup_citations` | Exact edge-deduplicated `group_cited_by_count` / `group_cited_by_groups`, refined `preferred_openalex_id`, `scope=group` | `POST /v1/authors/batch`, `/v1/authors` `institution`/`country`/`affiliation_search`, standalone `title_equal` fix, `select=version_group_summary,citation_counts_summary,doi_conflict,preprint_warning` |
| **v0.6.0** | Stable local retrieval & bounded full-scope matching | 492M metadata + 76.85M Earth Manticore + 2.65M arXiv + full-Earth `b017` groups | Conservative automatic matching (`automatic-bibliographic-v1`), record-level counts (`search_folding=false`) | Default indexed `/works` scope, explicit `search_scope=metadata`, spilling anti-join & bounded progress SQL, verified arXiv row hydration |
| **v0.5.0** | Conservative version relationship releases | Stratified Earth pilot + full arXiv exact seeds | Independent relationship releases, version-group API/UI switcher, raw records preserved | `/v1/works/{id}/version-group`, `/v1/version-groups/{id}`, group JSON download |
| **v0.4.0–v0.4.1** | Optional arXiv source & small entity directories | Kaggle arXiv (2010+) + imported small directories | Exact DOI arXiv ↔ OpenAlex publication-first display | `/v1/arxiv/works`, `/v1/arxiv/lookup`, subject hierarchy & small-directory browsing |
| **v0.3.0–v0.3.2** | Stable local search, entity catalogs & exports | Manticore Earth works + 28.8M authors + 121k institutions | Independent records only | Durable pinned exports (`JSONL.gz`/`CSV`/`DOI`/`ID`), optional keyless `auth_required: false`, responsive web UI |
| **v0.1.0–v0.2.0rc1** | Local OpenAlex snapshot baseline & community split | ClickHouse metadata + reference edges + optional Manticore | None | Core `/v1/*` and official-style routes, MIT community layout, Linux x86_64/ARM64 native engines |

---

## v1.0.0 (2026-12-21)

- **Stable community wrap-up milestone** (zero rebuild, zero ClickHouse/Manticore restart):
  - **Bounded read-only Citation Network (`GET /v1/works/{work_id}/citation-network`)**: returns focal work, ranked outgoing references, ranked incoming citations, and internal neighbor cross-citation edges (`scope=record|group`, `sort=impact|recent`, `include_overlay`, `include_lithub`).
  - **Overlay-only delta queries (`overlay_only=true`)**: query `oa_overlay_works_rt` exclusively or browse recent active additions directly from `oa_overlay.overlay_works` on `/v1/works` and `/works`.
  - **Five-workspace strict-CSP Web UI & configurable branding**: Literature Search (`/?query=...` deep links, 3-mode data scope), pure-SVG interactive Citation Network (`ui_network.js`, `ui_charts.js`, `ui_icons.js`), Entities & Scholars, Batch Workbench & Exports, and Data Foundation & Overlay Watermarks (human-readable per-source watermark rendering). Neutral `OpenAlex Local` defaults with sanitized workspace branding (`ui.brand_emblem`, `ui.brand_title`, `ui.brand_subtitle`, `ui.public_lithub_url`, `ui.public_lithub_label`).

## v0.9.0 (2026-12-16)

- **Permanent compactable incremental Overlay (`oa_overlay` + `oa_overlay_works_rt`)**:
  - Keep frozen snapshot generations (`oa_full_*`), sealed Manticore segments (`oa_mc_*`), and `projection-compatibility.json` byte-for-byte untouched while ingesting post-snapshot deltas and sidecar enrichments.
  - Add Fail-Closed `X-Ingest-Key` async HTTP ingestion routes (`POST /v1/overlay/batches`, `POST /v1/overlay/records`, `GET /v1/overlay/batches/{job_id}`, `POST /v1/overlay/compact`, `GET /v1/overlay/status`) independent of `auth_required`, with strict `allowed_handoff_roots` symlink/path-traversal protection, SHA-256 verification, and `.jsonl.zst` / `.jsonl.gz` / `.jsonl` streaming (`zstandard>=0.22,<1`).
  - Add single-writer `overlay-worker` supervised via `manage.py` and shared-lock offline CLI commands (`oa overlay-ingest`, `oa overlay-compact`, `oa overlay-status`).
  - Normalize 5 upstream delta formats (`openalex_api`, `crossref_api`, `eartharxiv_osf`, `hf_daily_papers`, `arxiv_oai`) plus native OpenAlex JSON; assign explicit `OVL:doi:...` / `OVL:arxiv:...` IDs without fabricating `W` IDs, and auto-promote `OVL -> W` with Manticore doc deletion and `overlay_id_aliases` redirects when OpenAlex IDs arrive.
  - Merge Overlay into `/works`, `/v1/works`, `/v1/works/lookup` (adding `scheme=arxiv`), `/v1/works/batch`, `/v1/works/{id}`, `/works/{id}`, and `/v1/arxiv/lookup` fallback via single-query multi-table Manticore search (`docid >= 2^60` + `suppressed_base_ids` `must_not`), with `?include_overlay=false` frozen-baseline opt-out.
  - Add `lithub_enrichment` to `VIRTUAL_WORK_FIELDS` (`?select=...,lithub_enrichment` or `?include_lithub=true`), keeping default OpenAlex JSON 100% pure, and display Overlay freshness, ESKS discipline tags, and fulltext availability badges in the strict-CSP Web UI.

## v0.8.2 (2026-12-13)

- **Web UI architecture & scholarly retrieval upgrade** (zero external CDNs, zero Node build chain, strict CSP):
  - Refactor monolithic static JS/CSS into native ES Modules (`app.js`, `ui_format.js`, `ui_state.js`, `ui_tools.js`) and modular `app.css`.
  - Compact single-row sticky masthead, removable Active Filter Chips, rich disambiguated autocomplete popovers for Author/Institution/Topic/Source, result-card keyword `<mark>` highlights, inline abstract expand, instant DOI/BibTeX copy, loading skeletons, query latency display, and `/` shortcut.
  - Detail reading pane adds multi-hop breadcrumb back button, one-click BibTeX/APA/RIS/DOI/ID Citation Copy Bar, pure-SVG `counts_by_year` sparkline + on-demand `/citation-counts` check, structured OA/PDF locations card, and Author Workspace (KPIs, `metadata`-scope link, on-demand Top-10 representative works).
  - Add Research Workbench drawer integrating Batch Lookup (`POST /v1/works/batch`, `POST /v1/authors/batch`), Reference Matcher (`POST /v1/references/match`), `localStorage` Search History & Saved Basket, and live System Monitor (`/status`, `/capabilities`, `/metrics?format=json`).

## v0.8.1 (2026-12-13)

- **Service configuration governance & operational hardening**:
  - `disk-emergency` stops only owned background write/batch jobs and `export-worker`, writes `var/run/resource-alerts.json`, and preserves online ClickHouse/Manticore/API by default (`disk_emergency_stop_engines: false`).
  - Enforce `workspace.claim()` across all profiles; record `app_version` in service state files for `version_drift` detection; intersect `cpu_affinity` safely against available CPUs.
  - Add bounded exponential-backoff auto-restart for stateless services (`api`, `export-worker`, `monitor`), keeping ClickHouse/Manticore and batch jobs fail-fast.
  - Disable Manticore `query_log` by default with `SIGUSR1` log rotation in `manticore_runtime.py` (keeping `manticore_engine.py` byte-identical); switch `diagnostics.backend_snapshot()` to ClickHouse + Manticore; make ClickHouse cache/reader parameters and `monitor` scan interval configurable.
  - Add CLI `oa index {author-works,group-metrics,dedup-citations,group-rank} {build,status}`, `oa config audit`, `oa state prune [--apply]`, and `RLIMIT_NOFILE`/drift checks in `oa doctor`.
- **Agent high-concurrency optimization & observability**:
  - Add thread-safe `cached_config()`, 2s manifest caching, and bounded immutable LRU hot caches (`hot_cache_entries`, `hot_cache_meta_entries`) for details, DOI/ORCID resolution, citation counts, and version groups.
  - Make Manticore broad/authorship query threads configurable (`manticore_broad_threads`, `manticore_authorship_threads`) and add explicit `per_worker_concurrency` overload shedding (`429 Retry-After: 1`).
  - Add zero-dependency `GET /metrics` (Prometheus + JSON) and `SLOW_REQUEST` warnings.
- **v0.8 end-to-end polish**:
  - Fix `exports.py` virtual `select`/CSV enrichment and `author_works_index` fast path in `metadata` exports; clarify `fold_versions` export contract.
  - Wire Web UI controls for `search_scope=metadata`, `fold_versions`, `group_cited_by_groups:desc`, diagnostic/dedup tags, detail `scope=record|group` citation switch, and author `country`/`affiliation_search` filters.

## v0.8.0 (2026-12-09)

- **Search folding & group-citation sorting (`search_folding=true`)**:
  - Materialize lightweight `{versions_db}.work_group_rank` (2.23M grouped works) from `members` + `group_metrics`.
  - Support `fold_versions=true` and `sort=group_cited_by_groups:desc|asc`, `group_cited_by_count:desc|asc`, `dedup_cited_by_groups:desc|asc` on both `/works` and `/v1/works`.
  - Author-filtered queries fold and sort globally across all of an author's works in ClickHouse before slicing Top-N (zero truncation); text queries use a bounded over-fetch window + group folding + re-ranking (lifting high-cited preprints paired with low-cited published versions).
  - `/status` reports `search_folding: true`, `search_folding_mode: "exact_author_and_windowed_search"`, `group_metrics_ready`, and `unified_dedup_citations_ready`.
- **Reuses existing Manticore indexes**: Zero rebuild of the 76.85M sealed Manticore segments; original OpenAlex JSON and schema-1/schema-2 producer signatures remain byte-identical.

## v0.7.3 (2026-12-09)

- **Unified citing-group deduplicated citations across all Earth works**:
  - Add resumable ClickHouse builder `openalex_api/work_dedup_metrics.py` (`{versions_db}.work_dedup_citations`) computing `local_cited_by_count`, `dedup_cited_by_groups`, and `citing_dedup_reduction` for all 76.85M Earth works (grouped and ungrouped alike).
  - Eliminate the 20% citation-basis inversion where grouped works previously used citing-group deduplication while ungrouped works used raw un-deduplicated counts.
  - Surface `dedup_cited_by_groups` and `citing_dedup_reduction` in both `citation_counts_summary` and `/v1/works/{id}/citation-counts`.

## v0.7.2 (2026-12-09)

- **Direct `author_works_index` fast path for `search_scope=metadata`**:
  - Execute filtering, counting, and sorting directly on `{db}.author_works_index` and hydrate only the requested `per_page` JSON records from `entities`, reducing cross-disciplinary `/works?search_scope=metadata&filter=authorships.author.id:...` queries from 15s 504 timeouts to `< 0.3s`.
  - Fallback literal `id IN (...)` prefiltering when additional non-indexed metadata predicates are combined with author/ORCID filters.

## v0.7.1 (2026-12-08)

- **Batch projection contracts & `/capabilities` updates**:
  - Add `citation_counts_summary` to virtual `select` fields on `/v1/works/batch`, `/v1/works/{id}`, `/v1/works`, and `/works`, and enrich `version_group_summary` with `state`, `relation_type`, `members`, and `citing_dedup_reduction`.
  - Support `filter=country:XX` on `/v1/authors` via the published 121k institutions catalog.
  - Add `fold_versions=true` support to official-style `/works` and update `/capabilities` with all batch endpoints, author filters, virtual fields, and `author_works_index_ready`.
  - Add resumable ClickHouse-native `openalex_api/author_works_index.py` builder covering all 492M imported works.

## v0.7.0 (2026-12-07)

- **Derived version-group metrics & canonical preference refinement (`openalex_api/version_metrics.py`)**:
  - Materialize `{versions_db}.group_metrics` with exact edge-deduplicated `group_cited_by_count` (`COUNT(DISTINCT citing)`), citing-group deduplicated `group_cited_by_groups`, and deduplicated `group_referenced_works_count`.
  - Refine `preferred_openalex_id` selection (`choose_preferred`) to prioritize clean published journal articles over mislabeled preprints or DOI-conflicted records while preserving `original_preferred_openalex_id`.
  - Add zero-external-call diagnostics `doi_conflict` and `preprint_warning` in virtual `select`.
  - Add `scope=group` (default `record`) on `/v1/works/{id}/citations`, `/references`, and `/citation-counts`, and optional `fold_versions=true` on `/v1/works`.
- **Author batch lookup, affiliation filtering & standalone `title_equal` fix**:
  - Add `POST /v1/authors/batch` (1–100 OpenAlex Author IDs or ORCIDs, uniform HTTP 200 with per-item status).
  - Support `filter=institution:I...` (alias for `current_institution`) and `affiliation_search=...` on `/v1/authors`.
  - Automatically add a lexical `name` prefilter for standalone `title_equal` queries (and exports), resolving 15s 504 timeouts.
- **Post-v0.6.0 maintenance included**:
  - Return HTTP 410 for explicitly requested retired relationship releases listed in `var/versions-retired.json`.
  - Add complete bilingual HTTP API reference (`docs/API-REFERENCE.md` and `docs/API-REFERENCE.zh-CN.md`).

## v0.6.0

- Default indexed work queries and matching export scope; explicit full-metadata mode.
- Bounded progress statistics and spilling source selection; exact rc10 read compatibility.
- Keyless remote qualification support and paired stable-release documentation.
- Existing indexes and qualified relationship releases are reused.

## 0.5.0 — v0.5.0

- Add independent resumable, input-pinned version relationship releases and a deterministic stratified Earth pilot.
- Reuse confirmed arXiv exact evidence; retain DOI/title candidates and conflicting/notice relationships for review.
- Add version-group API, evidence, matched/displayed labels, persistent manual selection and group JSON download.
- Preserve raw metadata/references, existing search indexes, pagination and selected/query export semantics.

## 0.4.1 — v0.4.1

- Browse small imported entity names without text indexes through both API contracts.
- Add subject hierarchy selection, vocabulary suggestions, saved URLs and directory-to-work navigation to the web UI.
- Reuse published work filters and export plans; retain OpenAlex/arXiv indexes and source provenance.

## 0.4.0 — v0.4.0

- Add optional Kaggle arXiv ingestion, provenance, resumable exact version associations and independent source storage/index qualification.
- Expose source-specific API/web search, confirmed publication-first details and pinned exports through the existing worker.
- Reuse existing OpenAlex indexes; source publication and software upgrades remain explicit and independent.

## 0.3.2 — v0.3.2

- Consolidate the responsive search workspace, filter reset/active hints and export selection counts.
- Explain snapshot reference gaps, separate relation failure states and retain unresolved target IDs.
- Show the running service version and synchronize bilingual project status/maintenance documentation.
- Reuse existing metadata/indexes; API query semantics and authenticated defaults are unchanged.

## 0.3.1 — v0.3.1

- Add explicit `auth_required: false` for keyless internal deployments; authentication remains enabled by default and invalid flag types are rejected.
- Automatically connect the web UI without a key, including export polling/downloads; report the policy in status, capabilities and OpenAPI.
- Preserve request limits and anonymous rate-limit accounting; keep existing data, keys and indexes.

## 0.3.0 — v0.3.0

- Promote the qualified retrieval/export implementation to a stable local-service release; only the application/package version changes.
- Reuse existing metadata, references and published indexes; freeze supported API behavior and keep official-parity extensions optional.

- Paired English/Chinese reader guides, shared concepts, workflow diagrams and documentation navigation.
- Agent-specific development instructions, implementation map and persistent-state/verification contracts.
- Clarified the common internal/community package and recorded post-upgrade capacity separately from isolated qualification.

## 0.3.0rc1 — v0.3.0-rc.1

- Durable, pinned works exports through API, CLI and web: JSONL.gz, CSV, DOI and ID lists; chunk hashes, cancellation, checkpoint recovery and independent worker.
- Incremental full institution and Earth-linked author catalogs reuse published work segments; parallel author membership extraction, snapshot/replay and explicit validation/publication.
- Author identity, institution and language filters, entity-to-works navigation, saved query URLs and batch selection in the web UI.
- Independent Earth bibliography regressions and query/export mixed-load qualification; native end-to-end checks include catalog publication and export downloads.
- Recoverable author/institution-to-work candidate indexes accelerate mandatory identity filters in queries and exports while retaining the original authorship predicate; large/negative/optional predicates keep exact scanning.
- Large identity candidates use the same Manticore HTTP SQL endpoint with a forced docid lookup, retaining native result counts and scroll tokens.
- Batch identifier resolution avoids per-record metadata queries. Source code and workspace remain separate for supervised services; read-only adoption writes new exports locally.


## 0.2.0rc1 — v0.2.0-rc.1

- Handle dotted snapshot directories when importing persisted Manticore tables,
  using a temporary path alias without changing snapshot bytes or index layout.

- Removed `oa snapshot plan/download`; snapshot acquisition is now documented
  as a user-managed step. `snapshot verify` remains local-only.
- Default pipeline profile is now `metadata`; saved Earth plans must resume with
  `--profile earth_sciences`. `engines ensure --search` opts into Manticore.

- Community baseline extracted with a fresh public history.
- MIT licensing, contributor documentation, source/data separation policy.
- Separate installed code, packaged rules and local data workspaces.
- User-managed snapshot download guidance and local legacy/current JSONL adapters.
- Metadata-only default processing; Earth text indexing is an explicit optional example.
- Hash-pinned Linux amd64/arm64 native engines with offline cache support.
- Resumable metadata processing; optional Earth collections, indexing and search validation.
- Source-derived query/load checks and isolated fresh-engine search recovery.
- Guarded read-only adoption of explicitly compatible published installations.
- Native synthetic end-to-end CI; full production parity is not claimed.

Candidate scope is frozen. It preserves the existing metadata and search layouts;
internal `0.1.0` deployments are not automatically upgraded. Existing published
indexes can be reused only under the documented projection/version checks.
See [release and operations](docs/RELEASE.md) for supported commands and limits.
