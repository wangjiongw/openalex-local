# OpenAlex Local API reference

[中文](API-REFERENCE.zh-CN.md) · [Documentation](INDEX.md)

Contract version: v1.0.0. Interface review: 2026-12-21. Public contracts and installation evidence are maintained separately.

## Contents

- [1. Connect and choose a route](#start)
- [2. Coverage and source boundaries](#scope)
- [3. Complete route inventory](#routes)
- [4. Local searches, filters and paging](#queries)
- [5. Official-style routes](#official)
- [6. Identifiers and returned records](#records)
- [7. References, citations and bibliography matching](#relations)
- [8. Entities, hierarchy and scholar workflows](#entities)
- [9. Version relationships](#versions)
- [10. Optional arXiv source](#arxiv)
- [11. Durable batch exports](#exports)
- [12. Python: search, then retrieve every reference](#python)
- [13. Errors, concurrency and troubleshooting](#errors)
- [Appendix A: official metadata filter fields](#metadata-fields)

<a id="start"></a>

## 1. Connect and choose a route

This reference describes the **v1.0.0** HTTP contract. Installations publish their own metadata, indexes and optional sources (including the optional [permanent Overlay](OVERLAY.md)). Check `/readyz` and `/capabilities` before assuming a feature or dataset is available. Use `/v1` for local application examples; `/{entity}` offers a supported subset of the official-style API, not full parity.

Set `BASE_URL` to your service origin, without a trailing slash. `127.0.0.1` reaches the caller's own network namespace. Another Pod must use the **service Pod's reachable IP or DNS name**, not its own loopback. All application requests use the API HTTP port; clients do not connect directly to ClickHouse or Manticore.

Community deployments default to authentication. Send `X-API-Key`, or `Authorization: Bearer …`. The legacy `api_key` query parameter is accepted but can leak into URL logs; prefer a header. Explicit `auth_required: false` installations omit credentials. The commands below target a keyless installation; add the header to curl and the Python helper when authentication is enabled. The UI, health and generated documentation routes are public; other routes follow the deployment's authentication configuration.

| Entry | Purpose |
| --- | --- |
| `/` | Browser search, details, relationships and exports |
| `/docs`, `/redoc` | Interactive/schema documentation |
| `/openapi.json` | Machine-readable route/schema inventory |
| `/healthz`, `/readyz` | Process health and backend readiness |
| `/capabilities`, `/status` | Supported queries, coverage and operational state |
| `/metrics` | Per-worker Prometheus (`text/plain`) or JSON (`?format=json`) latency, error, overload and cache metrics |

Some parameters are parsed dynamically and are not fully described in OpenAPI. Use this manual with `/capabilities`, not OpenAPI alone.

```bash
export BASE_URL='http://127.0.0.1:8088'
curl -fsS "$BASE_URL/readyz"
curl -fsS "$BASE_URL/capabilities"
curl -fsSG "$BASE_URL/v1/works" \
  --data-urlencode 'search=fengwu' \
  --data-urlencode 'search_field=title' \
  --data-urlencode 'per_page=10' \
  --data-urlencode 'select=id,doi,title,publication_year'
# Authenticated deployment:
# curl -fsS -H "X-API-Key: $OPENALEX_API_KEY" "$BASE_URL/capabilities"
```

<a id="scope"></a>

## 2. Coverage and source boundaries

| Operation | Dataset used |
| --- | --- |
| DOI/ID details, batch lookup, references/citations | Imported metadata, including works outside the text index |
| `/v1/works` search/filter listing | Published work text/indexed-filter scope |
| `/works` default, with a published Manticore work index | Published scope, even for author-only or year-only filtering |
| `/works` with positive exact identifier-only filters | Imported metadata unless an explicit indexed scope is requested |
| `/works?search_scope=metadata` | Imported metadata predicates; no text search |
| Author/institution/source/topic text search | The entity's own published catalog; not necessarily all imported entities |
| Small directory search | Imported directory names, no lexical index required |
| `/v1/arxiv/*` | Separately published arXiv source, not a union with OpenAlex search |

`search_scope=available` means all **published** segments, not all snapshot works. A named scope such as `earth_sciences` must actually be published. `metadata` is an explicit `/works` option, not a `/v1/works` escape hatch. In metadata-only deployments `/works` remains available without a text index. Unsupported indexed predicates fail; there is no silent full-metadata fallback. Broad metadata scans can exceed the request deadline.

Read `meta.search_scope`, `published_scopes`, `indexed_entities`, `count_relation` and `/capabilities.search_coverage`. `metadata_complete` describes import completeness; `global_search_complete` describes text coverage. Legacy `complete` flags in search/relations must not be used alone to infer missing metadata. Classification counts and indexed counts can differ; the published build defines searchable membership.

Snapshot data is frozen, not synchronized with upstream. Missing abstracts, DOI, OA links or references remain missing. `has_fulltext` and `pdf_url` are metadata signals, not promises of local PDFs or successful downloads. An out-of-scope reference can still resolve by ID/DOI; its title need not be searchable.

<a id="routes"></a>

## 3. Complete route inventory

All routes below are GET unless marked POST. Generic `{entity}` values are listed in section 8. Detail routes return one source record; listing routes generally return `meta` and `results`. Optional modules return an unavailable error if not published. Route-specific envelopes are described below.

| Method | Route | Parameters / body |
| --- | --- | --- |
| GET | `/healthz`, `/readyz`, `/status`, `/capabilities`, `/metrics` | optional `format=prometheus\|json` on `/metrics` |
| GET | `/v1/{entity}` | search/filter/paging/folding + optional `include_overlay=true`, `overlay_only=false`, `include_lithub=false` on works (section 4) |
| GET | `/v1/{entity}/{identifier}` | `select`, optional `include_overlay`, `include_lithub` (works) |
| GET | `/v1/works/lookup` | `identifier`, `scheme=doi\|pmid\|pmcid\|openalex\|arxiv`, `select`, `include_overlay`, `include_lithub` |
| GET | `/v1/{entity}/lookup` | `identifier`, `scheme=openalex`, `select` |
| POST | `/v1/works/batch` | `{"identifiers":[...]}` (IDs/OVL IDs/DOIs/arXiv); query `select`, `include_overlay`, `include_lithub` |
| POST | `/v1/authors/batch` | `{"identifiers":[...]}` (1–100 Author IDs or ORCIDs); query `select` |
| GET | `/v1/overlay/status` | Overlay readiness, counts, per-source watermarks, worker state ([OVERLAY.md](OVERLAY.md)) |
| POST | `/v1/overlay/batches` | Fail-Closed `X-Ingest-Key`; allowlisted `HANDOFF_MANIFEST.json` enqueue → `202` |
| POST | `/v1/overlay/records` | Fail-Closed `X-Ingest-Key`; `1..200` inline JSON records → `202` |
| GET | `/v1/overlay/batches/{job_id}` | Fail-Closed `X-Ingest-Key`; poll overlay job state & counts |
| POST | `/v1/overlay/compact` | Fail-Closed `X-Ingest-Key`; trigger `oa_overlay` & Manticore compaction → `202` |
| GET | `/v1/works/classification` | `identifier`, optional `scheme` |
| GET | `/v1/works/{work_id}/references` | `per_page`, `cursor`, `select`, `scope=record\|group` |
| GET | `/v1/works/{work_id}/citations` | `per_page`, `cursor`, `select`, `scope=record\|group` |
| GET | `/v1/works/{work_id}/related-works` | `select` |
| GET | `/v1/works/{work_id}/citation-counts` | `scope=record\|group` |
| GET | `/v1/works/{work_id}/citation-network` | `scope=record\|group`, `max_references`, `max_citations`, `sort=impact\|recent`, `include_overlay`, `include_lithub` |
| POST | `/v1/references/match` | `{"references":[...]}`; query `search_scope` |
| GET | `/v1/works/{work_id}/version-group` | — |
| GET | `/v1/works/{work_id}/version-candidates` | `relationship_release`, `cursor`, `per_page` |
| GET | `/v1/version-groups/{group_id}` | — |
| GET | `/v1/works/{work_id}/versions` | —; arXiv source links |
| GET | `/v1/arxiv/works` | source-specific query (section 10) |
| GET | `/v1/arxiv/lookup` | `identifier`, optional `include_overlay=true` (falls back to Overlay when absent from frozen arXiv release) |
| POST | `/v1/exports` | query or identifiers; format/projection options |
| GET | `/v1/exports` | `offset=0`, `limit=25` (1–100) |
| GET | `/v1/exports/{job}` | — |
| POST | `/v1/exports/{job}/{action}` | `action=cancel` or `resume`; no body required |
| GET | `/v1/exports/{job}/files/{name}` | committed file name |
| GET | `/{entity}` | official-style parameters (section 5) |
| GET | `/{entity}/{identifier}` | `select`; external ID support depends on entity |

<a id="queries"></a>

## 4. Local searches, filters and paging

`GET /v1/{entity}` accepts the following. Work-specific fields are not automatically valid for entity catalogs.

| Parameter | Default / bounds | Meaning |
| --- | --- | --- |
| `search` | empty; ≤2,000 characters | Lexical query, not embeddings |
| `search_field` | `all` | `all`, `title`, `title.exact`, `abstract`, `title_abstract_keywords`, `author`, `institution`, `source` |
| `author_search` | empty; ≤500 | Publication-time author-name condition on works; combines with text and filters |
| `title_equal` | absent; ≤8,191 | Normalized entire-title equality; accepts punctuation |
| `search_scope` | `available` | Published scope; see section 2 |
| `filter` | empty; ≤8,000 | Local filter grammar below |
| `corpus` | `all` | `core` means `is_xpac=false`; null is not core |
| `sort` | relevance descending with text/author search, otherwise ID ascending | Comma-separated `field:asc` / `field:desc` |
| `select` | all source fields | Comma-separated **top-level** field names (works also support virtual `version_group_summary`, `citation_counts_summary`, `doi_conflict`, `preprint_warning`); selected absent fields become null |
| `fold_versions` | `false` | Optional works parameter (`true`/`false`); collapses confirmed version-group duplicates (exact global folding for author queries and bounded-window folding for text queries) when `search_folding` is ready |
| `affiliation_search` | empty | Optional `/v1/authors` parameter; matches institution names/aliases via published institutions catalog (`filter` on `/v1/authors` also accepts `institution:I…` and `country:XX`) |
| `page` | 1; ≥1 | Offset paging within first 10,000 results |
| `per_page` | 25; 1–100 | Page size |
| `cursor` | absent | Opaque continuation; keep other parameters identical |
| `count` | `bounded` | `exact` requests exact count; bounded reports 10,000 with `gte` above that threshold |
| `group_by` | absent | Not supported on Manticore text/index listings; use metadata route where supported |

`all` searches title/name and abstract; use `title_abstract_keywords` to include keywords. `title.exact` selects the unstemmed title field, **not entire-title equality**; use `title_equal` for equality. Local `search` is a fielded lexical query with AND term matching and phrase boosting, not a general Boolean-language endpoint. Official-style text parameters support Boolean expressions (section 5). Manticore does not support fuzzy/proximity operators or spelling correction.

A standalone `title_equal` predicate can be slow on large indexes. When the full title is known, combine discriminative `search` terms and `search_field=title` with `title_equal` to narrow candidates while retaining equality.

Sort vocabulary: `relevance`, `id`, `year`, `cited_by_count`, `works_count`, `date`, plus derived group-citation sorts `group_cited_by_groups`, `group_cited_by_count`, and `dedup_cited_by_groups` on works when derived version metrics are materialized. Availability depends on entity and engine; date sorting is not supported by the deployed Manticore path. Use `year:desc` for work chronology. Counts/rankings are snapshot values, not current online citation metrics.

Filter grammar: comma = AND; `|` = same-field OR (maximum 100 alternatives); `!` = NOT; numeric/date ranges `low..high`, `>=value`, `<value`; `null` / `!null` = missing / present. Booleans use lowercase `true` / `false`. URL-encode values; do not concatenate unescaped user text into URLs.

| Local work filters | Values |
| --- | --- |
| `year`, `date`, `cited_by_count`, `fwci` | Numeric values/ranges; ISO date for `date` |
| `type`, `language`, `oa_status`, `license` | Source codes, e.g. `article`, `en`, `gold` |
| `is_oa`, `is_xpac`, `is_retracted`, `is_paratext`, `has_fulltext` | Boolean |
| `author`, `institution`, `source`, `primary_source`, `publisher` | Corresponding entity IDs |
| `topic`, `primary_topic`, `keyword`, `concept`, `funder`, `award` | Corresponding entity IDs |
| `domain`, `field`, `subfield` | Hierarchy IDs |
| `orcid`, `ror`, `issn`, `country` | External identifiers / country code |
| `earth_group` | Published collection group, if present |
| `id`, `name_exact` | Work ID / normalized name equality |

Catalog vocabulary additionally includes `works_count`, `current_institution`. Non-work catalog indexed filters are restricted to ID, exact name, type, country, works/citation counts and institution membership where projected. Check the target entity instead of applying all work filters to it.

Positive `/v1` author/institution/ORCID/ROR predicates must match the **same authorship**; negatives exclude any matching authorship. Official-style filters use work-level intersection. An author name is not an identity identifier.

Search response: `meta` contains generation/build, scope, indexed coverage, count/count_relation, per_page and next_cursor; `results` contains projected source records; `group_by` is null for local indexed search. Never infer a zero result count from a failed request.

For work listings, begin without a cursor or with `cursor=*`, then reuse `meta.next_cursor`. Keep page at 1/omit it during cursor paging. Search cursors bind query, projection, page size and data/build identity; typical TTL is 600 seconds and does not restart on every page. Relation and arXiv routes start **without** `cursor=*`. Version-candidate cursors have a separate release-bound format and a top-level `next_cursor`. Durable exports do not depend on browser cursor lifetime.

```bash
curl -fsSG "$BASE_URL/v1/works" \
  --data-urlencode 'search=fengwu' \
  --data-urlencode 'search_field=title' \
  --data-urlencode 'filter=year:2020..2026,is_oa:true' \
  --data-urlencode 'sort=cited_by_count:desc' \
  --data-urlencode 'select=id,doi,title,authorships,open_access' \
  --data-urlencode 'per_page=10'
```

<a id="official"></a>

## 5. Official-style routes

`GET /{entity}` accepts `filter`, `sort`, `select`, `page`, `per_page` (alias `per-page`), `cursor`, `group_by` (alias `group-by`), `sample`, `seed`, `mailto`, `api_key`, and supported text/scope options. Page size is 1–100. Use official field names such as `publication_year`, `authorships.author.id`, `open_access.is_oa`; do not blindly copy local shorthand.

Text parameters: `search`, `search.exact`, `search.title`, `search.title.exact`, `search.title_and_abstract`, `search.title_and_abstract.exact`, `search.title_abstract_keywords`. Filter aliases include `title.search`, `title.search.exact`, `title_and_abstract.search`, `title_and_abstract.search.exact`, `default.search`, `display_name.search`. Boolean AND/OR/NOT, parentheses and quoted phrases are supported by the parser; unsupported engine operations (fuzzy/proximity) still fail. `.exact` changes analysis; it does not guarantee whole-title equality.

Official filters support comma intersections, same-field `|` alternatives, `!` exclusion and typed ranges; string set `+` intersections and quoted literals are available where supported. Appendix A lists metadata vocabulary, **not an assurance that every predicate is indexed**. Graph filters `cites`, `cited_by`, `related_to`, grouping and sampling require an appropriate metadata query; graph-plus-text filtering is not supported.

For full metadata use explicit `search_scope=metadata` with no text. Grouping returns `group_by` buckets; multi-valued fields can overlap, so bucket sums need not equal work count. `select` cannot combine with `group_by`. `sample` is 1–10,000, cannot combine with cursor/grouping/sort; `seed` requires sample. Do not use a full-corpus aggregation as a health check. `/{entity}/random` is a one-record sample, not a deterministic lookup.

Example pairs: local `filter=author:A…` ↔ official `filter=authorships.author.id:A…`; `year` ↔ `publication_year`; `is_oa` ↔ `open_access.is_oa`; `source` ↔ `locations.source.id`; `primary_source` ↔ `primary_location.source.id`.

```bash
curl -fsSG "$BASE_URL/works" \
  --data-urlencode 'filter=doi:10.5194/gmd-9-3461-2016' \
  --data-urlencode 'select=id,doi,title'
curl -fsSG "$BASE_URL/works" \
  --data-urlencode 'search_scope=metadata' \
  --data-urlencode 'filter=doi:10.5194/gmd-9-3461-2016' \
  --data-urlencode 'select=id,doi,title,referenced_works'
```

<a id="records"></a>

## 6. Identifiers and returned records

`/v1/works/lookup` defaults to `scheme=doi`; supported work schemes are `doi`, `pmid`, `pmcid`, `openalex`. For a W ID pass `scheme=openalex`, or use `/v1/works/W…`. Generic entity lookup additionally accepts `orcid`, `ror`, `issn`, where the corresponding entity has those mappings. Prefer short canonical IDs in paths; encode URL/DOI identifiers as query parameters. Detail `select` returns top-level fields only; request `authorships`, not a nested selected path.

A unique lookup returns the record directly. Missing records return 404. Ambiguous identifiers return 409 with `status=ambiguous`, `generation`, `candidates` (up to 100) and `truncated`. Do not silently choose the first candidate.

`POST /v1/works/batch` takes 1–100 DOI/OpenAlex ID strings, each at most 2,048 characters. Response: `generation`, `results[]`, each with `input`, `status` (`found`, `not_found`, `ambiguous`) and `results[]` records. A malformed input can fail the request; not_found is not the same as invalid. For large lists, use exports or bounded batches.

| Record field | Meaning / caveat |
| --- | --- |
| `id`, `ids`, `doi` | OpenAlex and external identifiers; DOI can be null or shared ambiguously |
| `title`, `display_name`, `publication_year`, `publication_date`, `type`, `language` | Source bibliographic metadata |
| `authorships` | Ordered authors, identity IDs, affiliations, authorship positions and source names where provided |
| `primary_location`, `locations`, `best_oa_location` | Journal/repository, publication versions, landing/PDF URLs and licenses |
| `open_access` | `is_oa`, `oa_status`, `oa_url` and other source attributes |
| `abstract_inverted_index` | Token → positions; not a ready-made `abstract` string |
| `primary_topic`, `topics`, `keywords`, `concepts` | Source classifications and scores where supplied |
| `cited_by_count`, `counts_by_year`, `fwci` | Snapshot metrics; not necessarily equal to local reverse-edge totals |
| `referenced_works`, `related_works` | Source target IDs; expand through relation endpoints |
| `funders`, `awards`, `grants`, `biblio`, other fields | Retained when present; schema varies by record and snapshot |

Full JSON preserves unknown source fields. CSV has convenient derived columns; JSON `select=authors,abstract,is_oa` does not synthesize the CSV projections. To reconstruct an abstract, place each token at its listed positions and join in order; null or invalid structures must remain missing/error, not invented text. CSV `abstract_status` distinguishes present/missing/invalid.

```bash
curl -fsSG "$BASE_URL/v1/works/lookup" \
  --data-urlencode 'identifier=10.5194/gmd-9-3461-2016'
curl -fsS "$BASE_URL/v1/works/W2337225114?select=id,doi,title,authorships,abstract_inverted_index,open_access"
curl -fsS -X POST "$BASE_URL/v1/works/batch?select=id,doi,title" \
  -H 'Content-Type: application/json' \
  -d '{"identifiers":["W2337225114","10.5194/gmd-9-3461-2016"]}'
```

<a id="relations"></a>

## 7. References, citations and bibliography matching

| Route suffix on `/v1/works/W…/` | Meaning |
| --- | --- |
| `references` | Outgoing references recorded for this work |
| `citations` | Incoming edges: imported works whose references point to this work |
| `related-works` | Source `related_works`, not newly computed similarity |
| `citation-counts` | Source and local-edge counts for diagnosis |
| `citation-network` | Bounded local citation lineage subgraph (`nodes` + `edges` including neighbor `cross_citation` links) |

References/citations use `per_page=25` (1–100), `cursor`, `select`. Use canonical `W` + digits in relation paths. Each result is `{id, resolved, work}`; resolved targets carry full/projected metadata, unresolved targets have `work=null` and preserve the ID. Keep reading until `meta.next_cursor` is null. `related-works` accepts only `select` and returns the snapshot list with `meta.method=snapshot_related_works`.

`citation-counts` returns `cited_by_count`, `local_cited_by_count`, `snapshot_counts_by_year`, `raw_reference_array_length`, `unique_reference_edges`, `resolved_reference_targets`, generation and the legacy complete flag. Source arrays may contain duplicate edges; unavailable targets remain references. These counts answer different questions and should not be forced equal.

An arXiv/preprint record can have an empty outgoing reference list and many incoming citations: other works cite it, while its own bibliography was not captured. Check its source `referenced_works`, the published version and source dates. Neither this API nor the arXiv metadata API extracts references from PDFs. A published version can also lack references.

`POST /v1/references/match` accepts 1–20 reference objects: optional `doi` (≤2,048), `title` (≤2,000), `author`/`source` (≤500 each), `year` (1–9999). Query `search_scope=available` controls text candidate scope. Unique exact DOI can produce `matched`; DOI ambiguity remains `ambiguous`. Title-based results return `candidates` with `method=uncalibrated_bibliographic_ranking`, up to 10 candidates per reference, each `{score,work}`. Scores are not probabilities and do not automatically confirm identity or merge versions. Other statuses include `not_found` and `insufficient_information`.

```bash
curl -fsSG "$BASE_URL/v1/works/W2337225114/references" \
  --data-urlencode 'per_page=100' --data-urlencode 'select=id,doi,title,publication_year'
curl -fsS "$BASE_URL/v1/works/W2337225114/citation-counts"
curl -fsS -X POST "$BASE_URL/v1/references/match" \
  -H 'Content-Type: application/json' \
  -d '{"references":[{"doi":"10.5194/gmd-9-3461-2016"}]}'
```

<a id="entities"></a>

## 8. Entities, hierarchy and scholar workflows

Supported entity names: `works`, `authors`, `institutions`, `sources`, `publishers`, `funders`, `awards`, `topics`, `keywords`, `concepts`, `domains`, `fields`, `subfields`, `countries`, `continents`, `languages`, `licenses`, `institution-types`, `source-types`, `work-types`, `sdgs`.

Metadata existence is separate from name-index availability. Inspect `/capabilities.search_coverage.entities`; an unbuilt publisher/funder/award name index does not imply absent metadata or invalid work ID filters. Read details by ID, or use supported official-style metadata listings. Entity fields such as author ORCID/affiliations, source ISSNs/type, institution ROR/geo, and topic hierarchy remain source fields, not guaranteed populated values.

Small directories (`domains` through `sdgs` in the list above) support case-insensitive **literal display_name substring** search without a text index. `/v1` accepts `search_field=all` or `title` only, `search_scope=available`, `corpus=all`; no author_search/title_equal. Hierarchy: domain → field → subfield → topic. Earth and Planetary Sciences is field `19`, within Physical Sciences domain `3`; an Earth corpus may include related disciplines beyond field 19. `/v1/works/classification?identifier=…&scheme=…` reports classification label, reasons, state, rule_version and catalog_complete. A pending label is not a negative classification; classification is not a guarantee of index membership.

For a scholar list: (1) search `/v1/authors` by name, (2) inspect candidates' ORCID, affiliations and sample publications, (3) choose a verified author ID, (4) list works using `filter=author:A…`, (5) rank by `cited_by_count:desc` as a transparent proxy for representative works. Namesakes and split source profiles require disambiguation. This ranking is not an expert evaluation and remains limited to the selected scope. For all imported works of an author use explicit metadata scope, accepting its different performance. Export each resolved author's query for larger collections.

```bash
curl -fsSG "$BASE_URL/v1/authors" --data-urlencode 'search=Pierre Friedlingstein' --data-urlencode 'per_page=5'
curl -fsSG "$BASE_URL/v1/works" \
  --data-urlencode 'filter=author:A5006387896' \
  --data-urlencode 'sort=cited_by_count:desc' --data-urlencode 'per_page=10'
curl -fsSG "$BASE_URL/v1/fields" --data-urlencode 'search=Earth'
curl -fsSG "$BASE_URL/v1/works/classification" \
  --data-urlencode 'identifier=W2337225114' --data-urlencode 'scheme=openalex'
```

<a id="versions"></a>

## 9. Version relationships

`/v1/works/{work_id}/version-group` reads the published group for a work; `/v1/version-groups/{group_id}` reads a group directly. Responses include `relationship_release`, `generation`, `group_id`, `members`, `preferred_openalex_id`, evidence/state and `records` (`openalex_id`, original `record`). The work route also returns `requested_openalex_id`, `requested_record`, `automatic_display_allowed` and, for full-index releases, `processing_state`.

An existing work without a group returns `state=unmatched`, `group_id=null`, empty members/evidence and no preferred ID. This is not proof that no other version exists. Missing work/group returns 404; unavailable relationship module returns 503. Display the preferred publication only when the response permits it, retain a version selector and provenance, and load references for the **selected record ID**.

`version-candidates` exposes unresolved candidates with `relationship_release`, optional `cursor`, `per_page` (25, maximum 100). Its top-level `next_cursor` is separate from search paging; candidate presence is not a confirmed association. `/versions` instead returns optional arXiv source links, with source_release and source records. These are different contracts.

Version groups do not rewrite originals, deduplicate ordinary search counts/exports, sum citations, transfer OA status, or copy references to preprints. Automatic rule assessment has no independent precision claim. See [version relationships](VERSIONS.md) and [matching](VERSION-MATCHING.md).

```bash
curl -fsS "$BASE_URL/v1/works/W4232203994/version-group"
curl -fsS "$BASE_URL/v1/works/W4232203994/version-candidates?per_page=25"
curl -fsS "$BASE_URL/v1/works/W4232203994/versions"
```

<a id="arxiv"></a>

## 10. Optional arXiv source

`GET /v1/arxiv/works` searches the published source independently. It does not take OpenAlex `filter`, `select` or `page` parameters.

| Parameter | Values |
| --- | --- |
| `search` | Text; empty by default |
| `search_field` | `all` (default), `title`, `abstract`, `author` |
| `author_search` | Additional author text |
| `year` | `YYYY` or `YYYY..YYYY`; first-submission year |
| `category` | One arXiv category code, e.g. `cs.LG` |
| `sort` | `relevance` (default), `submitted:desc`, `submitted:asc`, `id:asc` |
| `per_page`, `cursor` | 25 default, 1–100; start without a cursor |

Response `meta` includes exact count (`count_relation=eq`), next_cursor, source, source_release and generation. `/v1/arxiv/lookup?identifier=…` retrieves one normalized arXiv record. Identifiers are arXiv IDs/recognized arXiv URLs, not OpenAlex W IDs.

Fields include `arxiv_id`, `id`, `title`, plain `abstract`, `authors`, `authors_parsed`, `categories`, `first_submitted`, `latest_submitted`, `publication_year`, `first_version`, `latest_version`, `versions`, `doi`, `doi_status`, `journal_ref`, `comments`, `license`, `update_date`, `report_no`, `url`, `source`, `type`, `raw_source`, `provenance`, `references_status`, `version_links`, `source_release`.

`publication_year` uses first submission; it need not equal journal publication year. `doi`/`journal_ref` can supply publication evidence but are not always present or uniquely resolvable. Inspect each link's kind/status and preferred_openalex_id: confirmed identity can refer to a preprint, not necessarily a publication. The number of processed arXiv seeds is not the number of publication matches. Source metadata contains no structured bibliography; licenses/links do not automatically establish OpenAlex OA flags. See [arXiv workflow](ARXIV.md).

```bash
curl -fsSG "$BASE_URL/v1/arxiv/works" \
  --data-urlencode 'search=fengwu' --data-urlencode 'per_page=10'
curl -fsSG "$BASE_URL/v1/arxiv/works" \
  --data-urlencode 'year=2020..2026' --data-urlencode 'category=cs.LG' \
  --data-urlencode 'sort=submitted:desc' --data-urlencode 'per_page=10'
```

<a id="exports"></a>

## 11. Durable batch exports

`POST /v1/exports` returns HTTP 202 and a job state with `id`. Provide **exactly one** of `query` or `identifiers`. Optional `source` defaults to `openalex`; use `arxiv` for the source-specific route/list. Formats: `jsonl.gz` (default), `csv`, `doi.txt`, `ids.txt`; no duplicate formats. Optional top-level `select` is a comma-separated field string; `csv_fields` is a unique column-name array.

OpenAlex query routes: `/v1/works` and `/works`. arXiv query route: `/v1/arxiv/works`, with `source=arxiv`. Queries export **all matching records**, not just the visible page. Query params exclude page/per_page/cursor, grouping, sample/seed, `fold_versions=true` and credentials. Query values must use supported scalar forms (OpenAlex strings/integers; use strings in portable requests). Exports follow the same scope decisions as listings (including `author_works_index` acceleration on `search_scope=metadata` author exports) and pin generation/build/source. Output order is stable ID order, independent of relevance ranking. Requested virtual `select` fields (`version_group_summary`, `citation_counts_summary`, `doi_conflict`, `preprint_warning`) and derived CSV columns (`dedup_cited_by_groups`, `group_cited_by_groups`, `version_group_state`) are batch-enriched automatically during export.

Identifier exports accept DOI/work ID strings (OpenAlex, ≤2,000 characters each) or arXiv identifiers for source=arxiv (up to 100,000 entries). All HTTP POST bodies are limited to 1 MiB, so split large requests by serialized size; there is no promised 100,000-item OpenAlex request capacity. Invalid, ambiguous and absent inputs are reported without automatically selecting a candidate. Duplicate inputs do not imply duplicate output records.

Default CSV columns: `id,doi,title,publication_year,authors,abstract,abstract_status,source,is_oa,oa_status,oa_url,cited_by_count`. Arrays/objects become JSON cells; formula-like text is escaped for spreadsheets. Full JSONL preserves source records unless select is used. Reference IDs are included, but referenced targets are **not automatically exported as extra records**. Missing DOI records remain in JSON/CSV/ID outputs with separate missing-doi outputs; DOI files alone are not a complete work inventory.

Poll `GET /v1/exports/{job}`. States: queued/running/paused/cancelled/failed/completed. `exported` counts committed records and may stay unchanged while a chunk is written. `files[]` lists committed outputs and SHA-256 hashes. Download each listed file through `/files/{name}`; `manifest.json` becomes downloadable on completion. Verify bytes against the listed hash. Never construct chunk names yourself or use the deployment's filesystem paths remotely.

`POST …/cancel` requests cancellation after a safe checkpoint; the response may still show running. `POST …/resume` queues recovery; running tasks must first be cancelled. Completed jobs remain completed. Receipts are checked by the worker before continuing. A paused/failed job needs its reported resource/backend problem resolved, not endless retries. API readiness does not prove the export worker is running; check `/capabilities.exports.worker_ready`. Default worker concurrency is two jobs, independent of caller limits.

Small end-to-end example (poll until completed before fetching the manifest):

```bash
curl -fsS -X POST "$BASE_URL/v1/exports" \
  -H 'Content-Type: application/json' \
  -d '{"identifiers":["W2337225114"],"formats":["jsonl.gz","csv","doi.txt","ids.txt"]}'
# Replace JOB with the returned id.
export JOB='<returned-job-id>'
curl -fsS "$BASE_URL/v1/exports/$JOB"
curl -fsS "$BASE_URL/v1/exports/$JOB/files/manifest.json" -o manifest.json
# Query payload examples (POST to /v1/exports):
# {"query":{"route":"/v1/works","params":{"search":"fengwu","search_field":"title"}},"formats":["jsonl.gz","csv"]}
# {"source":"arxiv","query":{"route":"/v1/arxiv/works","params":{"search":"fengwu"}},"formats":["jsonl.gz"]}
```

<a id="python"></a>

## 12. Python: search, then retrieve every reference

This standard-library example prints DOI/title pairs. It deliberately selects one search hit for demonstration; applications must resolve ambiguous matches first. Set a client timeout longer than the service deadline. Paging preserves query parameters and stops at a null cursor; for bulk durable work use exports. Add `X-API-Key` from your environment when required.

```python
import json
import os
import urllib.parse
import urllib.request

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8088").rstrip("/")
HEADERS = {}
if os.environ.get("OPENALEX_API_KEY"):
    HEADERS["X-API-Key"] = os.environ["OPENALEX_API_KEY"]

def get(path, **params):
    url = BASE + path + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as r:
        return json.load(r)

hits = get("/v1/works", search="fengwu", search_field="title", per_page=1,
           select="id,doi,title")
for work in hits["results"]:
    print(work.get("doi"), work.get("title"))
    work_id = work["id"].rsplit("/", 1)[-1]
    params = {"per_page": 100, "select": "id,doi,title,publication_year"}
    while True:
        page = get(f"/v1/works/{work_id}/references", **params)
        for target in page["results"]:
            record = target["work"]
            if target["resolved"]:
                print(record.get("doi"), record.get("title"))
            else:
                print("unresolved", target["id"])
        cursor = page["meta"].get("next_cursor")
        if not cursor:
            break
        params["cursor"] = cursor
```

<a id="errors"></a>

## 13. Errors, concurrency and troubleshooting

| HTTP | Meaning / handling |
| --- | --- |
| 200 | Successful read; empty results can be valid |
| 202 | Export accepted, not finished |
| 400 | Invalid official-style query (`error`, `message`) |
| 401 | Authentication missing/invalid |
| 404 | Record/job/file absent; export output may not yet be committed |
| 409 | Ambiguous identifier; inspect candidates |
| 410 | Explicit candidate relationship release retired; restart candidate paging on the current release |
| 413 | POST body exceeds 1 MiB |
| 422 | Local validation, unknown/unsupported parameters, invalid bounds/cursor; `detail` can be a string or validation list |
| 429 | Configured QPS/concurrency limit; `Retry-After: 1` |
| 503 | Backend/module unavailable, incomplete response or backend timeout |
| 504 | Overall request deadline exceeded |

Do not retry 400/422 without fixing the query. Retry transient read failures with a small bounded backoff; log the request and final failure. Export creation has no client idempotency key: a lost response must not trigger unlimited duplicate POSTs. Check job listings before creating another job.

Concurrent HTTP clients are supported. Default caller QPS/concurrency rejection is disabled, but workers, storage and memory remain finite. Start with a small pool (for example four concurrent requests), reuse connections in production clients, and measure latency/error rate before increasing it. Bulk requests reduce overhead; select reduces payload size. Arbitrary expensive metadata filters are not equivalent to indexed lookups. There is no universal latency SLA.

If search is empty: check scope, source, spelling and filters, then try DOI/ID lookup. If references are empty: inspect raw referenced_works, counts and linked publication. If search fails: inspect HTTP status and `/readyz`; metadata can be ready while search is unavailable. If an export is queued: check worker_ready. If a cursor expires: restart the query and deduplicate IDs, or use a durable export. If a query is unsupported: choose an explicit supported route/scope; never assume silent fallback.

Unsupported core features include live upstream synchronization, semantic/embedding search, calibrated fuzzy-match acceptance, PDF/full-text retrieval, spelling correction and multi-hop graph/text traversal. Public source documentation does not certify an installation's cross-Pod access, storage integrity or full-corpus performance. See [coverage](API-COVERAGE.md), [exports](SEARCH-EXPORT.md) and [operations](RELEASE.md).

<a id="metadata-fields"></a>

## Appendix A: official metadata filter fields

The following is the v0.6.0 declared metadata vocabulary by entity and type. Values depend on the source; published indexes support only a subset. Recheck `/capabilities.official_compatibility` after upgrades. Strings and external identifiers use their field-specific parsing rules.

### works

- `id`: `id`, `authorships.author.id`, `authorships.institutions.id`, `authorships.institutions.lineage`, `topics.id`, `keywords.id`, `concepts.id`, `funders.id`, `awards.id`, `referenced_works`, `related_works`, `sustainable_development_goals.id`, `grants.funder`, `primary_location.source.id`, `primary_location.source.host_organization`, `primary_location.source.host_organization_lineage`, `best_oa_location.source.id`, `best_oa_location.source.host_organization`, `best_oa_location.source.host_organization_lineage`, `locations.source.id`, `locations.source.host_organization`, `locations.source.host_organization_lineage`, `topics.domain.id`, `topics.field.id`, `topics.subfield.id`, `primary_topic.id`, `primary_topic.domain.id`, `primary_topic.field.id`, `primary_topic.subfield.id`.
- `str`: `display_name`, `title`, `type`, `type_crossref`, `language`, `indexed_in`, `open_access.oa_status`, `biblio.volume`, `biblio.issue`, `biblio.first_page`, `biblio.last_page`, `authorships.institutions.country_code`, `authorships.institutions.type`, `authorships.countries`, `grants.award_id`, `primary_location.source.issn`, `primary_location.source.issn_l`, `primary_location.source.type`, `primary_location.license`, `primary_location.version`, `primary_location.pdf_url`, `primary_location.landing_page_url`, `best_oa_location.source.issn`, `best_oa_location.source.issn_l`, `best_oa_location.source.type`, `best_oa_location.license`, `best_oa_location.version`, `best_oa_location.pdf_url`, `best_oa_location.landing_page_url`, `locations.source.issn`, `locations.source.issn_l`, `locations.source.type`, `locations.license`, `locations.version`, `locations.pdf_url`, `locations.landing_page_url`, `apc_list.currency`, `apc_list.provenance`, `apc_paid.currency`, `apc_paid.provenance`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`, `publication_year`, `referenced_works_count`, `locations_count`.
- `date`: `created_date`, `updated_date`, `publication_date`.
- `float`: `summary_stats.2yr_mean_citedness`, `fwci`, `citation_normalized_percentile.value`, `apc_list.value`, `apc_list.value_usd`, `apc_paid.value`, `apc_paid.value_usd`.
- `length`: `authors_count`.
- `bool`: `is_retracted`, `is_paratext`, `is_xpac`, `has_fulltext`, `open_access.is_oa`, `open_access.any_repository_has_fulltext`, `authorships.is_corresponding`, `citation_normalized_percentile.is_in_top_1_percent`, `citation_normalized_percentile.is_in_top_10_percent`, `primary_location.source.is_oa`, `primary_location.source.is_in_doaj`, `primary_location.is_oa`, `primary_location.is_accepted`, `primary_location.is_published`, `best_oa_location.source.is_oa`, `best_oa_location.source.is_in_doaj`, `best_oa_location.is_oa`, `best_oa_location.is_accepted`, `best_oa_location.is_published`, `locations.source.is_oa`, `locations.source.is_in_doaj`, `locations.is_oa`, `locations.is_accepted`, `locations.is_published`.
- `orcid`: `authorships.author.orcid`.
- `ror`: `authorships.institutions.ror`.
- `doi`: `doi`, `ids.doi`.
- `pmid`: `ids.pmid`, `pmid`.
- `pmcid`: `ids.pmcid`, `pmcid`.

### authors

- `id`: `id`, `last_known_institutions.id`, `last_known_institutions.lineage`.
- `str`: `display_name`, `last_known_institutions.country_code`, `last_known_institutions.type`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.
- `orcid`: `orcid`, `ids.orcid`.

### institutions

- `id`: `id`, `lineage`, `repositories.id`.
- `str`: `display_name`, `country_code`, `type`, `continent`, `geo.city`, `geo.region`, `geo.country_code`, `wikidata`, `ids.wikidata`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.
- `ror`: `ror`, `ids.ror`.
- `bool`: `is_global_south`.

### sources

- `id`: `id`, `host_organization`, `host_organization_lineage`.
- `str`: `display_name`, `type`, `country_code`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`, `apc_usd`.
- `issn`: `issn`, `issn_l`, `ids.issn`, `ids.issn_l`.
- `bool`: `is_oa`, `is_in_doaj`, `is_core`, `is_global_south`.

### publishers

- `id`: `id`, `parent_publisher`, `lineage`.
- `str`: `display_name`, `country_codes`, `wikidata`, `ids.wikidata`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`, `hierarchy_level`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.
- `ror`: `ror`, `ids.ror`.

### funders

- `id`: `id`.
- `str`: `display_name`, `country_code`, `ids.crossref`, `wikidata`, `ids.wikidata`, `crossref`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`, `awards_count`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.
- `bool`: `is_global_south`.
- `ror`: `ror`, `ids.ror`.
- `doi`: `doi`, `ids.doi`.

### awards

- `id`: `id`, `funder.id`.
- `str`: `display_name`, `funder_award_id`, `currency`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`, `start_year`, `end_year`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`, `amount`.

### topics

- `id`: `id`, `domain.id`, `field.id`, `subfield.id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### keywords

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### concepts

- `id`: `id`, `ancestors.id`.
- `str`: `display_name`, `wikidata`, `ids.wikidata`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`, `level`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### domains

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### fields

- `id`: `id`, `domain.id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### subfields

- `id`: `id`, `domain.id`, `field.id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### countries

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### continents

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### languages

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### licenses

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### institution-types

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### source-types

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### work-types

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### sdgs

- `id`: `id`.
- `str`: `display_name`.
- `int`: `cited_by_count`, `works_count`, `summary_stats.h_index`, `summary_stats.i10_index`.
- `date`: `created_date`, `updated_date`.
- `float`: `summary_stats.2yr_mean_citedness`.

### Presence / existence

- `works`: `has_doi`, `has_abstract`, `has_references`, `has_pdf_url`, `has_oa_accepted_version`, `has_oa_published_version`.
- `authors`: `has_orcid`.
- `institutions`: `has_ror`.
- `sources`: .
- `publishers`: `has_ror`.
- `funders`: `has_doi`, `has_ror`.
- `awards`: .
- `topics`: .
- `keywords`: .
- `concepts`: .
- `domains`: .
- `fields`: .
- `subfields`: .
- `countries`: .
- `continents`: .
- `languages`: .
- `licenses`: .
- `institution-types`: .
- `source-types`: .
- `work-types`: .
- `sdgs`: .
