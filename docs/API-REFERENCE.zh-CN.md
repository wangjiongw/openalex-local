# OpenAlex Local API 使用手册

[English](API-REFERENCE.md) · [文档导航](INDEX.zh-CN.md)

适用版本：v1.0.0。接口核对日期：2026-12-21。公共接口契约与本地部署证据分开维护。

## 目录

- [1. 接入与接口选择](#start)
- [2. 数据覆盖与来源边界](#scope)
- [3. 完整接口清单](#routes)
- [4. 本地搜索、过滤与分页](#queries)
- [5. 官方风格路由](#official)
- [6. 标识符与返回数据](#records)
- [7. 参考文献、被引与书目匹配](#relations)
- [8. 实体、学科层级与学者工作流](#entities)
- [9. 文献版本关联](#versions)
- [10. 可选 arXiv 来源](#arxiv)
- [11. 持久批量导出](#exports)
- [12. Python：搜索后读取全部参考文献](#python)
- [13. 错误、并发与排错](#errors)
- [附录 A：官方风格元数据过滤字段](#metadata-fields)

<a id="start"></a>

## 1. 接入与接口选择

本手册说明 **v1.0.0** HTTP 接口。各部署独立发布元数据、索引及可选来源（含可选[永久增量 Overlay](OVERLAY.zh-CN.md)），使用前通过 `/readyz` 和 `/capabilities` 确认可用性。本文应用示例优先使用 `/v1`；`/{entity}` 提供官方风格接口的已实现子集，并非完整复刻官方 API。

将 `BASE_URL` 设为服务地址，末尾不加 `/`。`127.0.0.1` 指向调用者自身的网络空间；其他 Pod 必须使用**服务所在 Pod 可达的 IP 或 DNS 名称**。所有应用请求走 API 的 HTTP 端口，无需直接访问 ClickHouse 或 Manticore。

社区部署默认启用认证，使用 `X-API-Key` 或 `Authorization: Bearer …`。兼容 `api_key` 查询参数，但它可能进入 URL 日志，建议使用请求头。明确配置 `auth_required: false` 的内部部署无需凭据。下方命令适用于免密部署；启用认证时，给 curl 和 Python 示例补充请求头。网页、健康检查和自动文档入口公开，其他接口遵循部署认证配置。

| 入口 | 用途 |
| --- | --- |
| `/` | 网页检索、详情、关系及导出 |
| `/docs`、`/redoc` | 交互式接口／Schema 文档 |
| `/openapi.json` | 机器可读的路由和 Schema |
| `/healthz`、`/readyz` | 进程健康与后端就绪状态 |
| `/capabilities`、`/status` | 查询能力、覆盖范围和运行状态 |
| `/metrics` | 单 Worker 的 Prometheus（`text/plain`）或 JSON（`?format=json`）延迟、错误、过载与缓存命中指标 |

部分参数在运行时动态解析，OpenAPI 没有完整列出，应结合本手册和 `/capabilities` 阅读。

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

## 2. 数据覆盖与来源边界

| 操作 | 使用的数据范围 |
| --- | --- |
| DOI／ID 详情、批量查找、参考／被引文献 | 已导入元数据，包含文本索引范围外的文献 |
| `/v1/works` 搜索和过滤列表 | 已发布文献索引范围 |
| 已发布 Manticore 文献索引时的默认 `/works` | 已发布索引；仅按作者或年份过滤也如此 |
| `/works` 仅包含正向精确标识符过滤 | 已导入元数据；显式指定索引范围时除外 |
| `/works?search_scope=metadata` | 已导入元数据条件查询，不支持文本搜索 |
| 作者／机构／期刊／Topic 文本搜索 | 各实体已发布目录，不一定覆盖全部已导入实体 |
| 小型目录搜索 | 已导入目录名称，无需文本索引 |
| `/v1/arxiv/*` | 单独发布的 arXiv 来源，不与 OpenAlex 搜索自动合并 |

`search_scope=available` 表示全部**已发布**索引分段，不表示快照中的所有文献。`earth_sciences` 等命名范围必须已发布。`metadata` 是 `/works` 的显式选项，不能作为 `/v1/works` 的全库开关。仅部署元数据时，`/works` 仍能使用。不支持的索引条件会报错，不会静默改为全库扫描；大范围元数据扫描可能超时。

读取 `meta.search_scope`、`published_scopes`、`indexed_entities`、`count_relation` 和 `/capabilities.search_coverage` 判断范围。`metadata_complete` 表示导入完整性，`global_search_complete` 表示文本覆盖。不能单凭搜索／关系接口的历史 `complete` 字段判断元数据是否缺失。分类数量和索引数量可能不同，实际可搜索成员以已发布 build 为准。

快照是冻结数据，不自动与上游同步。缺失摘要、DOI、OA 链接或参考文献不会自动补齐。`has_fulltext`、`pdf_url` 是元数据属性，不保证本地存在 PDF 或能够成功下载。索引范围外的参考文献仍可用 ID／DOI 解析，但不一定能按标题搜索。

<a id="routes"></a>

## 3. 完整接口清单

下表除标为 POST 外均为 GET。通用 `{entity}` 可用值见第 8 节。详情接口返回一条源记录，列表通常返回 `meta` 与 `results`。未发布的可选模块会返回不可用错误，各专用响应结构见后文。

| Method | Route | Parameters / body |
| --- | --- | --- |
| GET | `/healthz`, `/readyz`, `/status`, `/capabilities`, `/metrics` | `/metrics` 可选 `format=prometheus\|json` |
| GET | `/v1/{entity}` | search/filter/paging/folding + works 可选 `include_overlay=true`、`overlay_only=false`、`include_lithub=false`（第 4 节） |
| GET | `/v1/{entity}/{identifier}` | `select`，works 可选 `include_overlay`、`include_lithub` |
| GET | `/v1/works/lookup` | `identifier`, `scheme=doi\|pmid\|pmcid\|openalex\|arxiv`, `select`, `include_overlay`, `include_lithub` |
| GET | `/v1/{entity}/lookup` | `identifier`, `scheme=openalex`, `select` |
| POST | `/v1/works/batch` | `{"identifiers":[...]}`（支持 ID / OVL ID / DOI / arXiv）；query `select`, `include_overlay`, `include_lithub` |
| POST | `/v1/authors/batch` | `{"identifiers":[...]}`（1–100 个 Author ID 或 ORCID）；query `select` |
| GET | `/v1/overlay/status` | Overlay 就绪态、文献/侧表计数、各来源 watermark 与 worker 状态（[OVERLAY.zh-CN.md](OVERLAY.zh-CN.md)） |
| POST | `/v1/overlay/batches` | Fail-Closed `X-Ingest-Key`；提交白名单内 `HANDOFF_MANIFEST.json` → `202` |
| POST | `/v1/overlay/records` | Fail-Closed `X-Ingest-Key`；直推 `1..200` 条 JSON 记录 → `202` |
| GET | `/v1/overlay/batches/{job_id}` | Fail-Closed `X-Ingest-Key`；轮询 Overlay 作业状态与计数 |
| POST | `/v1/overlay/compact` | Fail-Closed `X-Ingest-Key`；触发 `oa_overlay` 与 Manticore 压缩 → `202` |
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
| GET | `/v1/arxiv/lookup` | `identifier`，可选 `include_overlay=true`（冻结 arXiv 基线未命中时回查 Overlay） |
| POST | `/v1/exports` | query or identifiers; format/projection options |
| GET | `/v1/exports` | `offset=0`, `limit=25` (1–100) |
| GET | `/v1/exports/{job}` | — |
| POST | `/v1/exports/{job}/{action}` | `action=cancel` or `resume`; no body required |
| GET | `/v1/exports/{job}/files/{name}` | committed file name |
| GET | `/{entity}` | official-style parameters (section 5) |
| GET | `/{entity}/{identifier}` | `select`; external ID support depends on entity |

<a id="queries"></a>

## 4. 本地搜索、过滤与分页

`GET /v1/{entity}` 支持下列参数。文献专用字段不自动适用于其他实体目录。

| 参数 | 默认值／限制 | 含义 |
| --- | --- | --- |
| `search` | 空；最多 2,000 字符 | 词法搜索，不是 embedding 检索 |
| `search_field` | `all` | `all`、`title`、`title.exact`、`abstract`、`title_abstract_keywords`、`author`、`institution`、`source` |
| `author_search` | 空；最多 500 字符 | 文献发表时的作者姓名条件，可与文本和过滤组合 |
| `title_equal` | 未设；最多 8,191 字符 | 规范化后的完整标题相等，支持标点 |
| `search_scope` | `available` | 已发布范围，见第 2 节 |
| `filter` | 空；最多 8,000 字符 | 下述本地过滤语法 |
| `corpus` | `all` | `core` 表示 `is_xpac=false`，不包含 null |
| `sort` | 有文本／作者搜索时相关度降序，否则 ID 升序 | 逗号分隔的 `field:asc`／`field:desc` |
| `select` | 全部源字段 | 逗号分隔的**顶层**字段（文献还支持虚拟字段 `version_group_summary`、`citation_counts_summary`、`doi_conflict`、`preprint_warning`）；所选缺失字段返回 null |
| `fold_versions` | `false` | 可选文献参数（`true`/`false`）；在 `search_folding` 就绪时折叠已确认版本组重复成员（作者查询全局精确折叠，文本检索有界窗口折叠） |
| `affiliation_search` | 空 | 可选 `/v1/authors` 参数；通过已发布机构目录按机构名称/别名筛选作者（`/v1/authors` 的 `filter` 同时支持 `institution:I…` 与 `country:XX`） |
| `page` | 1；≥1 | 前 10,000 条内的页码分页 |
| `per_page` | 25；1–100 | 每页数量 |
| `cursor` | 未设 | 不透明续页标记；其他参数保持一致 |
| `count` | `bounded` | `exact` 请求精确数量；有界计数超过 10,000 时返回 10,000 和 `gte` |
| `group_by` | 未设 | Manticore 索引列表不支持；需要时使用支持的元数据路由 |

`all` 搜索标题／名称和摘要；需要关键词时使用 `title_abstract_keywords`。`title.exact` 选择不做词干化的标题字段，**不等于完整标题相等**；相等匹配应使用 `title_equal`。本地 `search` 是字段词法查询，包含词项 AND 匹配与短语加权，并非通用布尔表达式接口。官方风格文本参数支持布尔表达式（第 5 节）。Manticore 不支持模糊／邻近算符或拼写纠正。

独立的 `title_equal` 条件在大型索引上可能很慢。已知完整标题时，可同时传入有区分度的 `search` 和 `search_field=title` 缩小候选，并保留 `title_equal` 作相等判定。

排序词汇为 `relevance`、`id`、`year`、`cited_by_count`、`works_count`、`date`，物化衍生版本组指标后文献还支持 `group_cited_by_groups`、`group_cited_by_count` 与 `dedup_cited_by_groups`，具体取决于实体与引擎；当前 Manticore 路径不支持日期排序，文献时间排序可用 `year:desc`。被引计数是快照值，不是当前线上实时指标。

过滤语法：逗号表示 AND；`|` 表示同字段 OR（最多 100 个备选值）；`!` 表示 NOT；数值／日期支持 `low..high`、`>=value`、`<value`；`null`／`!null` 表示缺失／存在。布尔值使用小写 `true`／`false`。对参数进行 URL 编码，不直接拼接未经转义的用户输入。

| 本地文献过滤字段 | 值 |
| --- | --- |
| `year`、`date`、`cited_by_count`、`fwci` | 数字／范围；`date` 为 ISO 日期 |
| `type`、`language`、`oa_status`、`license` | 来源代码，如 `article`、`en`、`gold` |
| `is_oa`、`is_xpac`、`is_retracted`、`is_paratext`、`has_fulltext` | 布尔值 |
| `author`、`institution`、`source`、`primary_source`、`publisher` | 对应实体 ID |
| `topic`、`primary_topic`、`keyword`、`concept`、`funder`、`award` | 对应实体 ID |
| `domain`、`field`、`subfield` | 学科层级 ID |
| `orcid`、`ror`、`issn`、`country` | 外部标识符／国家代码 |
| `earth_group` | 已发布集合分组（如有） |
| `id`、`name_exact` | 文献 ID／规范化名称相等 |

目录词汇还包括 `works_count`、`current_institution`。非文献索引目录的过滤限于已投影的 ID、精确名称、类型、国家、文献／被引数及机构关联。不能将全部文献过滤字段套用到目录。

`/v1` 正向作者／机构／ORCID／ROR 条件必须命中**同一 authorship**；负向条件排除含任何匹配 authorship 的文献。官方风格条件是文献层面的交集。作者姓名不能当作唯一身份。

搜索响应的 `meta` 包含 generation/build、范围、索引覆盖、count/count_relation、per_page 和 next_cursor；`results` 为所选源记录；本地索引查询的 `group_by` 为 null。请求失败不能当作零条结果。

文献列表首次请求可不传游标，或传 `cursor=*`，之后使用 `meta.next_cursor`。游标分页时 page 保持 1 或省略。搜索游标绑定查询、投影、页大小和数据／索引版本；常见有效期为 600 秒，后续翻页不会重置有效期。关系与 arXiv 接口首次请求**不传 `cursor=*`**。版本候选游标另有绑定关联 release 的格式，其 `next_cursor` 位于顶层。持久导出不依赖网页游标有效期。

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

## 5. 官方风格路由

`GET /{entity}` 支持 `filter`、`sort`、`select`、`page`、`per_page`（别名 `per-page`）、`cursor`、`group_by`（别名 `group-by`）、`sample`、`seed`、`mailto`、`api_key` 及已实现的文本／范围参数。每页 1–100 条。使用 `publication_year`、`authorships.author.id`、`open_access.is_oa` 等官方字段名，不直接照搬本地简写。

文本参数：`search`、`search.exact`、`search.title`、`search.title.exact`、`search.title_and_abstract`、`search.title_and_abstract.exact`、`search.title_abstract_keywords`。过滤别名包括 `title.search`、`title.search.exact`、`title_and_abstract.search`、`title_and_abstract.search.exact`、`default.search`、`display_name.search`。解析器支持 AND／OR／NOT、括号和双引号短语，但引擎不支持的模糊／邻近操作仍会失败。`.exact` 改变文本分析方式，不保证完整标题相等。

官方过滤支持逗号交集、同字段 `|` 备选、`!` 排除和类型化范围；适用字段还支持字符串集合 `+` 交集与引号字面值。附录 A 列的是元数据词汇，**不代表每个条件都已建索引**。`cites`、`cited_by`、`related_to` 图关系条件、分组和抽样需要适当的元数据查询；不支持图关系与文本联合过滤。

全量元数据查询显式使用 `search_scope=metadata`，不带文本。分组通过 `group_by` 返回桶；多值字段可能重叠，各桶数量之和不一定等于文献数。`select` 不能和 `group_by` 同用。`sample` 范围 1–10,000，不能和游标／分组／排序同用；`seed` 必须伴随 sample。不要以全库聚合作为健康检查。`/{entity}/random` 是单条抽样，不是确定性详情查询。

字段对照：本地 `filter=author:A…` ↔ 官方 `filter=authorships.author.id:A…`；`year` ↔ `publication_year`；`is_oa` ↔ `open_access.is_oa`；`source` ↔ `locations.source.id`；`primary_source` ↔ `primary_location.source.id`。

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

## 6. 标识符与返回数据

`/v1/works/lookup` 默认 `scheme=doi`；文献支持 `doi`、`pmid`、`pmcid`、`openalex`。传 W ID 时用 `scheme=openalex`，或直接访问 `/v1/works/W…`。通用实体 lookup 还支持 `orcid`、`ror`、`issn`，前提是实体有对应映射。路径优先用短规范 ID，DOI／URL 标识符用编码后的查询参数。`select` 只选择顶层字段，例如取 `authorships`，不传其嵌套路径。

唯一匹配直接返回记录，未找到返回 404。标识符歧义返回 409，包含 `status=ambiguous`、`generation`、最多 100 个 `candidates` 和 `truncated`，不能静默选择第一个候选。

`POST /v1/works/batch` 接收 1–100 个 DOI／OpenAlex ID 字符串，每个最多 2,048 字符。响应包含 `generation`、`results[]`，各项有 `input`、`status`（`found`、`not_found`、`ambiguous`）和记录 `results[]`。格式错误可能导致整个请求失败，not_found 不等于格式无效。大清单使用导出或分批请求。

| 记录字段 | 含义／注意事项 |
| --- | --- |
| `id`、`ids`、`doi` | OpenAlex 和外部标识符；DOI 可缺失或有歧义 |
| `title`、`display_name`、`publication_year`、`publication_date`、`type`、`language` | 来源中的书目信息 |
| `authorships` | 有序作者、身份 ID、机构、署名位置与来源姓名（如提供） |
| `primary_location`、`locations`、`best_oa_location` | 期刊／仓储、发表版本、落地页／PDF URL 和许可 |
| `open_access` | `is_oa`、`oa_status`、`oa_url` 等来源属性 |
| `abstract_inverted_index` | 词语→位置列表，不是现成的 `abstract` 字符串 |
| `primary_topic`、`topics`、`keywords`、`concepts` | 来源分类与已有分数 |
| `cited_by_count`、`counts_by_year`、`fwci` | 快照指标，不保证等于本地反向引用边数 |
| `referenced_works`、`related_works` | 来源目标 ID，通过关系接口展开 |
| `funders`、`awards`、`grants`、`biblio` 等 | 有则保留，具体字段随记录与快照而异 |

完整 JSON 保留未知源字段。CSV 提供方便阅读的派生列；JSON 中 `select=authors,abstract,is_oa` 不会自动生成 CSV 的投影字段。重建摘要需按位置放置词语并连接；null 或无效结构应保持缺失／报错，不能生成虚构文本。CSV 的 `abstract_status` 区分 present／missing／invalid。

```bash
curl -fsSG "$BASE_URL/v1/works/lookup" \
  --data-urlencode 'identifier=10.5194/gmd-9-3461-2016'
curl -fsS "$BASE_URL/v1/works/W2337225114?select=id,doi,title,authorships,abstract_inverted_index,open_access"
curl -fsS -X POST "$BASE_URL/v1/works/batch?select=id,doi,title" \
  -H 'Content-Type: application/json' \
  -d '{"identifiers":["W2337225114","10.5194/gmd-9-3461-2016"]}'
```

<a id="relations"></a>

## 7. 参考文献、被引与书目匹配

| `/v1/works/W…/` 下的路由后缀 | 含义 |
| --- | --- |
| `references` | 本文引用的参考文献，出边 |
| `citations` | 已导入文献中引用本文的记录，入边 |
| `related-works` | 来源的 `related_works`，不是现场计算相似度 |
| `citation-counts` | 来源计数与本地边计数，用于诊断 |
| `citation-network` | 有界局部引文脉络子图（`nodes` + 含邻居内部互引边 `cross_citation` 的 `edges`） |

参考／被引文献支持 `per_page=25`（1–100）、`cursor`、`select`。路径使用 `W` 加数字的规范 ID。每条结果为 `{id, resolved, work}`：可解析目标含完整／所选元数据，未解析目标 `work=null` 且保留 ID。持续读取至 `meta.next_cursor` 为 null。`related-works` 只接受 `select`，返回快照列表，`meta.method=snapshot_related_works`。

`citation-counts` 返回 `cited_by_count`、`local_cited_by_count`、`snapshot_counts_by_year`、`raw_reference_array_length`、`unique_reference_edges`、`resolved_reference_targets`、generation 及历史 complete 标志。来源数组可能有重复边，未找到目标元数据的引用也仍然有效。这些计数含义不同，不能要求全部相等。

arXiv／预印本记录可能没有出边参考文献，却有很多被引入边：其他论文引用了它，但它自身的书目没有被采集。应检查源 `referenced_works`、发表版及来源日期。本 API 和 arXiv 元数据 API 都不会从 PDF 提取参考文献；发表版本身也可能缺参考列表。

`POST /v1/references/match` 接收 1–20 条书目对象，可含 `doi`（最多 2,048 字符）、`title`（2,000）、`author`／`source`（各 500）、`year`（1–9999）。查询参数 `search_scope=available` 控制文本候选范围。唯一精确 DOI 可返回 `matched`；DOI 歧义保留为 `ambiguous`。标题匹配返回 `candidates`，`method=uncalibrated_bibliographic_ranking`，每条书目最多 10 个 `{score,work}` 候选。分数不是概率，不自动确认身份或合并版本。其他状态包括 `not_found`、`insufficient_information`。

```bash
curl -fsSG "$BASE_URL/v1/works/W2337225114/references" \
  --data-urlencode 'per_page=100' --data-urlencode 'select=id,doi,title,publication_year'
curl -fsS "$BASE_URL/v1/works/W2337225114/citation-counts"
curl -fsS -X POST "$BASE_URL/v1/references/match" \
  -H 'Content-Type: application/json' \
  -d '{"references":[{"doi":"10.5194/gmd-9-3461-2016"}]}'
```

<a id="entities"></a>

## 8. 实体、学科层级与学者工作流

实体名包括：`works`、`authors`、`institutions`、`sources`、`publishers`、`funders`、`awards`、`topics`、`keywords`、`concepts`、`domains`、`fields`、`subfields`、`countries`、`continents`、`languages`、`licenses`、`institution-types`、`source-types`、`work-types`、`sdgs`。

存在元数据不等于已有名称索引。查看 `/capabilities.search_coverage.entities`；出版商／资助方／项目名称索引未构建，不代表元数据不存在或文献 ID 过滤不可用。可按 ID 读详情，或使用支持的官方风格元数据列表。作者 ORCID／机构、来源 ISSN／类型、机构 ROR／地理位置和 Topic 层级都是源字段，不保证每条都有值。

小型目录（上面列表从 `domains` 到 `sdgs`）无需文本索引，支持不区分大小写的 **display_name 字面子串**搜索。`/v1` 只接受 `search_field=all` 或 `title`、`search_scope=available`、`corpus=all`，不支持 author_search/title_equal。层级为 domain → field → subfield → topic。地球与行星科学是 field `19`，属于物理科学 domain `3`；地学集合可以扩展包含 field 19 之外的相关学科。`/v1/works/classification?identifier=…&scheme=…` 返回分类标签、理由、状态、rule_version、catalog_complete。pending 不能当作非地学，分类也不保证已纳入索引。

查询学者名单的流程：① `/v1/authors` 按姓名搜索；② 查看候选的 ORCID、机构和示例论文；③ 确认作者 ID；④ 用 `filter=author:A…` 查论文；⑤ 按 `cited_by_count:desc` 选高被引代表作。同名作者或来源拆分的身份需要辨别。该排名是可解释的近似方法，不是专家评价，且受查询范围限制。要查作者在全部已导入元数据中的论文，显式选择 metadata 范围，并接受不同的性能。大清单可按确认的作者查询创建导出。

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

## 9. 文献版本关联

`/v1/works/{work_id}/version-group` 读取文献的已发布关联组；`/v1/version-groups/{group_id}` 直接读取组。响应含 `relationship_release`、`generation`、`group_id`、`members`、`preferred_openalex_id`、证据／状态及 `records`（`openalex_id`、原始 `record`）。文献路由还返回 `requested_openalex_id`、`requested_record`、`automatic_display_allowed`，全索引 release 还含 `processing_state`。

已有文献但没有关联组时，返回 `state=unmatched`、`group_id=null`、空 members/evidence 和空 preferred ID；这不能证明不存在其他版本。找不到文献／组返回 404，关联模块不可用返回 503。仅在响应允许时优先展示发表版，保留版本切换和来源说明，参考文献按**当前选中的记录 ID**获取。

`version-candidates` 展示未确认候选，可带 `relationship_release`、`cursor`、`per_page`（默认 25，最多 100）。顶层 `next_cursor` 与搜索分页不同，存在候选不代表已确认关联。`/versions` 则返回可选 arXiv 来源链接、source_release 和来源记录，两者契约不同。

版本组不改写原记录，不对普通搜索计数／导出去重，不累加被引数，不转移 OA 状态，不把发表版参考文献复制给预印本。自动规则审核没有独立精确率证明。参见[版本关联](VERSIONS.zh-CN.md)和[版本匹配](VERSION-MATCHING.zh-CN.md)。

```bash
curl -fsS "$BASE_URL/v1/works/W4232203994/version-group"
curl -fsS "$BASE_URL/v1/works/W4232203994/version-candidates?per_page=25"
curl -fsS "$BASE_URL/v1/works/W4232203994/versions"
```

<a id="arxiv"></a>

## 10. 可选 arXiv 来源

`GET /v1/arxiv/works` 独立检索已发布来源，不接受 OpenAlex 的 `filter`、`select` 或 `page`。

| 参数 | 值 |
| --- | --- |
| `search` | 文本，默认空 |
| `search_field` | `all`（默认）、`title`、`abstract`、`author` |
| `author_search` | 附加作者姓名文本 |
| `year` | `YYYY` 或 `YYYY..YYYY`，指首次提交年份 |
| `category` | 单个 arXiv 分类代码，如 `cs.LG` |
| `sort` | `relevance`（默认）、`submitted:desc`、`submitted:asc`、`id:asc` |
| `per_page`、`cursor` | 默认 25，1–100；首次不传游标 |

响应 `meta` 含精确 count（`count_relation=eq`）、next_cursor、source、source_release、generation。`/v1/arxiv/lookup?identifier=…` 查询单条规范化 arXiv 记录，标识符为 arXiv ID／可识别 arXiv URL，不是 OpenAlex W ID。

字段包括 `arxiv_id`、`id`、`title`、纯文本 `abstract`、`authors`、`authors_parsed`、`categories`、`first_submitted`、`latest_submitted`、`publication_year`、`first_version`、`latest_version`、`versions`、`doi`、`doi_status`、`journal_ref`、`comments`、`license`、`update_date`、`report_no`、`url`、`source`、`type`、`raw_source`、`provenance`、`references_status`、`version_links`、`source_release`。

`publication_year` 为首次提交年份，不一定等于期刊发表年份。`doi`／`journal_ref` 可提供发表证据，但可能缺失或不能唯一解析。要检查链接的 kind/status 和 preferred_openalex_id：确认身份也可能只关联到预印本，并非发表版。已处理的 arXiv seed 数不等于发表匹配数。来源元数据不含结构化参考书目，许可／链接也不能直接转换成 OpenAlex OA 标志。参见 [arXiv 工作流](ARXIV.zh-CN.md)。

```bash
curl -fsSG "$BASE_URL/v1/arxiv/works" \
  --data-urlencode 'search=fengwu' --data-urlencode 'per_page=10'
curl -fsSG "$BASE_URL/v1/arxiv/works" \
  --data-urlencode 'year=2020..2026' --data-urlencode 'category=cs.LG' \
  --data-urlencode 'sort=submitted:desc' --data-urlencode 'per_page=10'
```

<a id="exports"></a>

## 11. 持久批量导出

`POST /v1/exports` 返回 HTTP 202 和包含 `id` 的任务状态。`query` 与 `identifiers` **必须且只能提供一个**。可选 `source` 默认 `openalex`，arXiv 查询／清单使用 `arxiv`。格式支持 `jsonl.gz`（默认）、`csv`、`doi.txt`、`ids.txt`，不可重复。顶层可选 `select` 是逗号分隔字段字符串，`csv_fields` 是无重复列名数组。

OpenAlex 查询路由为 `/v1/works` 或 `/works`；arXiv 为 `/v1/arxiv/works` 且 `source=arxiv`。查询导出**全部匹配记录**，并非当前页。params 不接受 page/per_page/cursor、分组、sample/seed、`fold_versions=true` 或凭据。参数值应使用支持的标量形式（OpenAlex 为字符串／整数，通用示例推荐字符串）。导出与列表采用相同范围判定（`search_scope=metadata` 作者导出自动复用 `author_works_index` 高速路径），并固定 generation/build/source。输出按稳定 ID 排序，不保留相关度排名顺序。所选虚拟 `select` 字段（`version_group_summary`、`citation_counts_summary`、`doi_conflict`、`preprint_warning`）与衍生 CSV 列（`dedup_cited_by_groups`、`group_cited_by_groups`、`version_group_state`）在导出时自动批量增强。

清单导出接受 DOI／文献 ID（OpenAlex 每项最多 2,000 字符）；`source=arxiv` 接受 arXiv 标识符（最多 100,000 项）。所有 HTTP POST 请求体上限为 1 MiB，大清单应按序列化大小拆分；并不保证单次 OpenAlex 请求能装下 100,000 项。无效、歧义和缺失输入会报告，不自动选候选。重复输入不代表重复输出记录。

CSV 默认列为 `id,doi,title,publication_year,authors,abstract,abstract_status,source,is_oa,oa_status,oa_url,cited_by_count`。数组／对象为 JSON 单元格，类似公式的文本进行表格安全转义。不使用 select 时 JSONL 保留完整源记录。原始参考 ID 随记录导出，但**不会自动追加参考目标的完整记录**。缺 DOI 文献保留在 JSON／CSV／ID 输出并另有 missing-doi 输出；仅 DOI 文件不能代表完整文献集合。

轮询 `GET /v1/exports/{job}`。状态为 queued/running/paused/cancelled/failed/completed。`exported` 仅统计已提交记录，分块写入期间可能不变。`files[]` 列出已提交文件和 SHA-256。用 `/files/{name}` 下载所列文件，完成后可下载 `manifest.json`。按所列哈希校验文件字节，不自行猜测分块文件名，也不让远程客户端使用服务器文件系统路径。

`POST …/cancel` 请求在安全检查点后取消，立即响应可能仍为 running。`POST …/resume` 将任务排队恢复，运行中任务须先取消；完成任务仍保持 completed。worker 会校验回执后继续。paused／failed 应先处理报告的资源或后端问题，不能无限重试。API 就绪不证明导出 worker 在运行，应查 `/capabilities.exports.worker_ready`。默认 worker 同时处理两个任务，独立于调用者限流。

小规模完整示例（轮询到 completed 后再下载 manifest）：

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

## 12. Python：搜索后读取全部参考文献

以下标准库示例输出 DOI／标题。示例只取首个搜索命中演示，实际应用应先确认匹配身份。客户端超时应长于服务截止时间。翻页保持查询参数一致，到 null 游标结束；大规模持久任务使用导出。启用认证时从环境变量补充 `X-API-Key`。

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

## 13. 错误、并发与排错

| HTTP | 含义／处理 |
| --- | --- |
| 200 | 读取成功，空列表可能有效 |
| 202 | 导出已接受，不表示已完成 |
| 400 | 官方风格查询参数无效，返回 `error`、`message` |
| 401 | 缺失或无效认证 |
| 404 | 记录／任务／文件不存在；导出文件也可能尚未提交 |
| 409 | 标识符歧义，应检查候选 |
| 410 | 显式指定的版本候选 release 已退役；从当前 release 重新开始候选分页 |
| 413 | POST 请求体超过 1 MiB |
| 422 | 本地校验、未知／不支持参数、范围或游标无效；`detail` 可为字符串或校验列表 |
| 429 | 配置的 QPS／并发上限触发，`Retry-After: 1` |
| 503 | 后端／模块不可用、结果不完整或后端超时 |
| 504 | 请求整体超过截止时间 |

400／422 应修改参数后再请求。瞬时读取失败采用有限次数退避，记录请求和最终错误。导出创建没有客户端幂等键，丢失响应后不能无限重复 POST，应先查看任务列表。

支持并发 HTTP 请求。默认不启用调用者 QPS／并发拒绝，但 worker、存储和内存容量有限。建议从小连接池（如并发 4）开始，在实际客户端复用连接，测量延迟和错误率后再扩大。批量请求可减少开销，select 可减少响应体。昂贵元数据过滤的性能不等于索引查找，没有通用延迟 SLA。

搜索为空时先核对范围、来源、拼写和条件，再试 DOI／ID。参考文献为空时核对原始 referenced_works、计数与关联发表版。请求失败时查看状态码和 `/readyz`，元数据就绪不等于搜索就绪。导出排队时检查 worker_ready。游标失效后重启查询并按 ID 去重，或改用持久导出。不支持的条件需改用明确支持的路由／范围，不能假设自动回退。

核心尚不支持上游自动同步、语义／embedding 搜索、校准后的模糊匹配自动确认、PDF／全文获取、拼写纠正及多跳图关系／文本遍历。公共源码文档不证明某次部署的跨 Pod 可达性、存储完整性或全库性能。参见[覆盖说明](API-COVERAGE.zh-CN.md)、[导出说明](SEARCH-EXPORT.zh-CN.md)和[运维](RELEASE.zh-CN.md)。

<a id="metadata-fields"></a>

## 附录 A：官方风格元数据过滤字段

以下按实体列出 v0.6.0 声明的元数据字段与类型。实际值取决于来源；已发布索引只支持其中一部分。附录不是动态 OpenAPI 的替代品，部署升级后应重新查看 `/capabilities.official_compatibility`。字符串／外部标识符按相应字段规则解析。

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

### 字段存在性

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
