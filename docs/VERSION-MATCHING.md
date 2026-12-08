# Full-index version matching (v0.6 candidate)

## v0.6.0 maintenance baseline

Published indexes are the default work-list scope. Explicit `search_scope=metadata`
retains full imported predicates; exact identifier lookups retain imported coverage.
Query exports use the same decision. See [coverage and migration](API-COVERAGE.md)
and the [release notes](releases/v0.6.0.md).

Bounded SQL processing and rc10 read compatibility are delivered. Existing indexes
and qualified relationships are reused; software deployment and data publication
remain separate. Earlier milestone sections below describe delivery history.

[中文](VERSION-MATCHING.zh-CN.md) · [Version details](VERSIONS.md)

This optional workflow associates separate OpenAlex records. It reuses the
published works index and retains every confirmed group in its parent release,
including arXiv groups outside the selected discipline. It never overwrites work
JSON, references, OA, citation counts, search results, paging or export IDs.
The existing stable service can continue serving its published relationships
while the new workflow runs. Software deployment and relationship publication
are separate operations.

## Inputs and processing

Start with a verified metadata generation, published text build, verified
collection and published parent relationship release. The first implementation
requires that parent; the existing arXiv workflow can create it.

1. **Features:** sequentially read title, full author identities, year, type and
   identifiers from frozen Manticore attributes into a separate ClickHouse
   directory. No text reindex or per-record API call is required. Durable batch
   checkpoints and content digests support replay. Feature writes are read back;
   an interrupted checkpoint replays through idempotent replacing tables.
2. **Pilot:** rank only work IDs under an explicit 8 GiB/two-thread query bound,
   freeze the selected-ID receipt, then read back and checkpoint feature payloads
   in bounded batches. This avoids sorting complete payloads at full-corpus scale.
   Select approximately one million uniformly hash-ordered works
   across the entire published work index. This is independent of the old 100k
   pilot. Later batches exclude all previously processed IDs.
3. **Candidates:** normalized titles, author/content-word blocks and bounded
   native title-term fallback for preprints. Content-word blocks use the four
   longest informative words as a proxy for rare terms; corpus-frequency rare
   terms are not implemented. Shared DOI candidates resolve against all imported
   metadata and remain review candidates. Legacy explicit arXiv associations are
   inherited. Titles retrieve only from the published text scope.
4. **Assessment:** automatic rules are the default, without human labels or sample
   quotas. Optional `--review-mode independent` exports disjoint study components
   for development (500 pairs), blind associations (600) and negatives (400).
5. **Groups and validation:** preserve the parent's complete snapshot and add
   only automatically assessed or independently calibrated, directly verified publication stars. Every
   new member must match its publication anchor. Competing publications or links
   between existing groups remain candidates. Validate coverage and both
   directions of group membership before publication.

Features, candidate retrieval and confirmation policy have separate identities.
The feature directory includes its posting projection, so a change to that
projection requires another directory. Confirmation-only changes can reuse it.
Raw records are hydrated for proposed confirmations and explicit DOI targets
outside the text scope; candidate generation does not read all full work JSON.
Do not remove the feature database, checkpoints, retained parent releases or
index dependencies while a release references them.

## Conservative automatic association

The default `--review-mode automatic` uses deterministic rules, not a model or
synthetic human labels. It requires the existing conflict-free 0.99/0.85/0.03
checks, an exact normalized title of at least four words and 20 characters,
strong author identity, a unique publication anchor, and at most three years
between versions. Known parent pairs are retained through the parent snapshot.
Every proposed source is checked against its frozen raw digest and notice flags;
competing stars and parent-group conflicts remain unresolved. Unresolved records
stay available as candidates and do not block the batch pending human action.

Automatic decisions record `automatic_bibliographic`, their policy and
`independent_review: false`. API status and group downloads expose the mode; the
web UI identifies these associations as automatically assessed. There is no
empirical precision guarantee or human-calibration pass. The 600-pair and
100-per-stratum requirements below apply only to independent review.

The year window is ±10; missing years remain review. At most 200 candidates are
retained per work; saturation is marked `overflow_review`, never unmatched.
Author names are weak evidence. Require a shared ORCID or two stable author IDs;
both genuinely single-author records sharing one author ID are an exception.
Automatic bibliographic association is limited to preprint/publication pairs.
Notices, retractions, numerical/negation conflicts, duplicate DOI ambiguities,
publication duplicates and extensions remain review.

Title similarity is an explainable string score, **not a probability**. The
candidate policy exposes a 0.99/0.98/0.97/0.96 diagnostic grid; this initial
holdout freezes automatic acceptance at **0.99** and token overlap at **0.85**, with a minimum candidate margin of **0.03**.
Competing anchors are screened at the least strict grid value. Lower acceptance
thresholds require a new policy and an independent holdout, rather than tuning
against already-seen blind labels.

With `--review-mode independent`, a human reviewer must supply `same_study`, `different_study` or `uncertain`, a
reviewer identifier and `independent_review: true`. Do not generate labels to
make the gate pass. All 600 blind pairs must be accepted true associations,
without automatic hard-negative errors. Zero errors in 600 gives a one-sided
95% precision lower bound of approximately 99.5%; this is not corpus recall.
Only strata with at least 100 blind examples are eligible. A failed or consumed
holdout cannot be relabeled to obtain a pass. Compatible later batches may reuse
a passed calibration with recorded parent provenance.

## Commands

Run the installed `oa` with the intended workspace. The examples use portable
release names; local paths and corpus counts do not belong in Git.

```bash
oa versions plan --profile full-index --release earth_match_pilot \
  --pilot-size 1000000 --workers 4
oa versions run --release earth_match_pilot --until validate
oa versions status --release earth_match_pilot
# Stop safely, then continue the same frozen inputs:
oa versions stop --release earth_match_pilot
oa versions resume --release earth_match_pilot --until validate
```

Automatic runs continue through assessment, groups and validation by default;
publication is a separate command. `automatic-review.json` records the policy,
evaluated/eligible/unresolved counts and absence of independent calibration.
`--until review` only prepares the automatic policy; full assessment occurs while
building groups. Reuse compatible completed features/candidates in a new release
when changing assessment policy; never edit an old release or manufacture labels.

```bash
oa versions publish --release earth_match_pilot
```

For optional independent review, the release directory under `var/versions/` contains `review-development.json`,
`review-blind.json` and a private `review-package.json` with the frozen role map.
Reviewers use the first two; combine their labels into a JSON document containing
`identity`, `independent_review: true` and `pairs` (`id`, `label`, `reviewer`).
Do not expose the role map/scores to blind reviewers.

```bash
oa versions plan --profile full-index --release earth_match_independent \
  --review-mode independent
oa versions run --release earth_match_independent --until review
oa versions review-import --release earth_match_independent --labels /local/reviews.json
oa versions run --release earth_match_independent --until validate
oa versions publish --release earth_match_independent
# Subsequent cumulative batches, core first, then author-supported, then broad:
oa versions plan --profile full-index --release earth_match_core \
  --stratum 01_core_journals --batch-size 5000000
```

Use frozen group names from the selected build. Run each new release through the
same stages. There is no unattended promotion past an incomplete audit. Without
labels, groups/validate can still create and publish a compatible snapshot of
inherited confirmed relationships plus new **pending** candidates; this never
confirms novel bibliographic pairs. The default `run` stops at review.

## API, web and operations

- `/v1/works/{id}/version-group`: confirmed group and original requested record;
  schema-2 responses also distinguish processed/not processed.
- `/v1/works/{id}/version-candidates`: evidence, review state, processing state,
  optional `relationship_release`, `per_page`, and a release/work-pinned cursor.
- `/v1/version-groups/{id}`: selected release's original member metadata.
- `/v1/works/{id}/versions` continues returning arXiv source associations.

The web page distinguishes confirmed members from pending candidates and shows
evidence without transferring bibliographies. Counts and exports remain records.
Feature coverage, matching coverage, audit and publication are separate states.
An entirely scanned collection does not mean every work has another version.

Progress files report committed records, candidate counts, overflows, processed
bytes, workers, speed and ETA. Start conservatively and compare query latency
under load before increasing workers. A same-Pod check does not establish remote
Pod reachability or high-concurrency capacity. Do not restart metadata/search
engines or bypass checksum validation for this workflow. Keep a compatible old
runtime and relationship pointer for rollback.

Candidate lookup batches are bounded by both row count and escaped UTF-8 SQL bytes (128 KiB per value list), below the standard 256 KiB parser limit. This applies to title/author postings, feature targets, DOI lookup and parent membership. Oversized individual retrieval keys keep the source in overflow review.

Offline candidate workers also bound concurrent independent ClickHouse reads; batches retain deterministic result order and the same byte limits. Year-window rejection and proven upper bounds on string similarity avoid computing scores for pairs the original policy would discard. Candidate rules, retained evidence and independent-review gates remain unchanged. Measure foreground API latency before raising offline workers.

## Large review datasets and recovery

Candidate consumers use bounded keyset pages, closing each HTTP response before
processing its records. Review reads compact evidence and IDs in 10,000-row pages
into `review-staging.sqlite`, using FULL synchronization and DELETE journaling.
Each transaction commits its input cursor with the rows; a failed page resumes
from the last committed cursor. It does not rerun feature extraction or matching.

The staging database retains first-direction pair deduplication, deterministic
rank order and every graph connection, rather than millions of full payloads in
Python memory. Connected components use iterative path compression, and each
component's review partition is calculated once. Full metadata is fetched only
for the selected review pairs. Quotas, blind separation and independent-label
requirements are unchanged; insufficient independent components remain a failed
acceptance gate. Graph construction can restart from compact local staging.

`review-progress.json` reports ingest, component construction and selection;
its units are candidate/graph records, distinct from processed source works.
A committed package can regenerate interrupted public exports without resampling.
Changed input identities or a package that differs from committed staging fail.

The review implementation is included in the relationship signature. Upgrading
it requires a new relationship release and retained compatible runtime; reuse
completed sample, coverage and candidate tables only after comparing semantic
identities and persisted counts/content receipts. Never edit an old signature.
The active published pointer remains unchanged until separate qualification.

Native title fallback shares one HTTP client across a batch's bounded worker
pool, then closes it after all workers finish, including on query failure. It
does not initialize a new connection pool and TLS context for each work. Empty
fallback batches create no client. Query text, result limits, evidence and review
gates are unchanged. This implementation change requires a new relationship
release/runtime; compatible frozen features and acknowledged candidate progress
may be reused with count/content proofs rather than recomputing them.

Version feature rule v2 normalizes Manticore's JSON scalar retraction flags
(`"0"`/`"1"`) before notice detection. Boolean, integer 0/1 and JSON literal
strings are accepted; unrecognized values stop extraction. Ordinary false flags
do not block a work, while genuine retractions and notice titles/types still do.
The earlier rule could treat a nonempty `"0"` as true and leave no eligible blind
pairs. Its feature payloads, candidate decisions and review packages cannot be
reused unchanged: create a new relationship release and regenerate these derived
artifacts. Frozen metadata and text indexes remain reusable; no text reindex is
required. Keep the existing release/runtime and do not rewrite its signatures.

## CPU acceleration and checkpoint migration (rc9)

`--workers` bounds database retrieval concurrency. `--score-workers` separately
selects 1–16 persistent CPU scoring processes; the default is 1. Workers retain
exact string scores, source-level candidate margins and ordering. They never open
database clients or commit checkpoints. The coordinator writes and reconciles
2,000-source batches; parallel mode prepares at most one further batch. A failed
worker stops the batch without advancing its checkpoint. The job stops if its
process tree exceeds the configured RSS budget (64 GiB by default); no GPU/NPU is required.

Publication stars use bounded parent lookups and writes of at most 2,000 groups
or 16 MiB. Each chunk is read back before its anchor checkpoint advances. Parent
imports have a separate receipt, so resuming cannot overwrite completed extensions
with an older parent snapshot. Cross-chunk competing anchors still block links.

```bash
oa versions plan --profile full-index --release earth_match_fast \
  --stratum 03_author_supported --batch-size 5000000 \
  --workers 8 --score-workers 8
# First pause the source; retain its original software and input artifacts.
oa versions stop --release earth_match_previous
# After the source has exited and reports paused:
oa versions migrate --release earth_match_fast --from-release earth_match_previous
oa versions resume --release earth_match_fast --until validate
```

The target must have the same parent, selection, features and decision policy.
Migration checks ordered SHA256 content receipts and counts for frozen sample IDs,
features, candidate rows and coverage, and excludes uncommitted source tails. It
reuses the acknowledged candidate checkpoint, then rebuilds assessment/groups as
needed. A new implementation always gets a new release; old manifests and
signatures are never rewritten. Only explicitly qualified historical producers
are readable; unknown signatures fail. Historical read compatibility does not
permit running or publishing an old release with the new producer.

CLI status and HTTP version status include `progress_summary`. Its strict counters
are associated source records within fully checked coverage, fully checked source
records, and total frozen candidate source records. Candidate-generation visits,
directional pair counts and overflows are separate. Expensive association counts
are cached at validation/publication, not recomputed on HTTP requests. Missing
optional progress evidence surfaces a progress error without disabling valid
published associations. During a running batch, new associations are not counted
until assessment, validation and publication finish.

## Bounded automatic assessment (rc10)

Automatic assessment stores accepted candidates, feature hashes and the global
member-to-anchor conflict index in `assessment.sqlite`. Each page commits its
data and cursor together after unresolved-review writes succeed. Resume continues
at that committed cursor; global conflicts still block links across pages and
group chunks. Raw-record verification has durable per-record results. Group
writes keep their existing read-back and anchor checkpoint. Retain this SQLite
file with the release; it is a recovery dependency, not a disposable cache.

The workspace setting `version_memory_gib` controls the process-tree RSS guard
(default 64). Operators with measured headroom may raise it, for example to 128;
it does not allocate memory or replace bounded processing. Exceeding the budget
pauses the offline job and leaves the published service pointer unchanged.
There is no automatic retry loop. Page-level checks can briefly overshoot the
budget. Upgrading a historical release requires a new release and verified
migration; the old in-memory assessment cannot be recovered from its counter.

Migration hashes payload bytes with SHA256 inside ClickHouse, then hashes the
ordered ID/digest rows. This preserves cryptographic content checks while avoiding
transfer of complete candidate JSON. These receipts use a new algorithm label;
historical receipts and signatures remain unchanged. Assessment rules, original
records, text indexes and reference ownership are unchanged.

Operators may retire historical relationship data by listing release names in
`var/versions-retired.json` as `{"retired_releases":["old_release"]}`. Explicit
candidate requests and valid candidate cursors for those releases return HTTP 410;
restart paging without a historical release. Current groups and candidate queries
continue normally. Keep original release manifests for lineage; this registry
does not alter their signatures or publication evidence.

## Optional derived group metrics and folding (v0.7.0)

`openalex_api.version_metrics` builds an optional, signature-independent ClickHouse
table `{versions_db}.group_metrics` on top of a published relationship release without
modifying original OpenAlex records or schema-1/schema-2 matching modules:

- **Deduplicated group citations**: `group_cited_by_count` computes `COUNT(DISTINCT citing)`
  across all members in `references_in` (never summing member `cited_by_count`), and
  `group_cited_by_groups` further collapses citing works sharing a version group.
- **Deduplicated reference union**: `group_referenced_works_count` counts unique outgoing
  references across group members; `/v1/works/{id}/citations`, `/references`, and
  `/citation-counts` accept `scope=group` (default `record`).
- **Refined canonical preference**: `choose_preferred` prioritizes clean published journal
  records without `doi_conflict` or `preprint_warning` over mislabeled preprints while
  retaining `original_preferred_openalex_id` for auditability.
- **Batch projection & optional folding**: `/v1/works/batch` and `/v1/works/{id}` support
  `version_group_summary`, `doi_conflict`, and `preprint_warning` in `select`; `/v1/works`
  supports optional `fold_versions=true` (default `false`) to collapse duplicate group
  members on a page into their preferred record.
