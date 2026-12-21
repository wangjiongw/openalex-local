# 查询覆盖与限制

接口参数、响应字段与可运行示例见 [API 使用手册](API-REFERENCE.zh-CN.md)。

## v0.9.0 永久增量 Overlay 约定

v0.9.0 新增可选的永久增量 Overlay（`oa_overlay` + `oa_overlay_works_rt`），启用并提交
批次后默认并入 `/works`、`/v1/works`、`/v1/works/lookup`（新增 `scheme=arxiv`）、
`/v1/works/batch`、`/v1/works/{id}`、`/works/{id}` 以及 `/v1/arxiv/lookup` 回查，同时
保持冻结的 `oa_full_*` 与 `oa_mc_*` 产物零改动。传入 `?include_overlay=false`（或在 `/works` 使用 `?search_scope=metadata`）可显式回退纯冻结快照基线；
在 `/v1/works` 与 `/works` 传入 `?overlay_only=true` 可专门浏览或检索快照后新增的 Overlay 文献。
只读接口 `GET /v1/works/{work_id}/citation-network` 在零重索引前提下返回有界局部引文脉络子图
（中心文献 + 排序后的前驱参考文献 + 后继施引文献 + 邻居之间的内部互引边 `cross_citation`，
同时支持 `scope=record|group` 与 `OVL:...` 标识）。尚未进入 OpenAlex
的新论文使用显式 `OVL:doi:<doi>` / `OVL:arxiv:<arxiv_id>` 标识，并在后续 `W...` 到达
时自动晋升归并及登记别名重定向。`lithub_enrichment` 侧表通过 `?select=...,lithub_enrichment`
或 `?include_lithub=true` 按需返回，保持默认文献 JSON 纯净。`/v1/overlay/*` 写入接口独立
强制 Fail-Closed `X-Ingest-Key` 鉴权（不受 `auth_required=false` 影响）。详见
[OVERLAY.zh-CN.md](OVERLAY.zh-CN.md)。

## v0.8.1 稳定版约定

v0.8.1 保持 v0.6.0 范围契约不变，并补充了可选衍生表能力（全库 `author_works_index`、
统一施引去重 `work_dedup_citations`、`group_metrics` / `work_group_rank`）、`/works`
与 `/v1/works` 的可选 `fold_versions=true` 与 `sort=group_cited_by_groups:desc|asc`、
`scope=group` 引文/参考文献查询、`POST /v1/authors/batch`、作者 `institution`/`country`/
`affiliation_search` 过滤、查询与导出通用的虚拟 `select` 字段（`version_group_summary`、
`citation_counts_summary`、`doi_conflict`、`preprint_warning`）、`GET /metrics` 以及
面向高并发 Agent 的热点缓存与线程调优能力。

部署中已有 Manticore 文献索引时，`/works` 默认查询已发布索引范围，包括作者和年份过滤；
响应明确范围，不表示全学科文本覆盖。`/v1/works` 保留索引查询语义。仅含精确标识符的
过滤、DOI/ID 详情仍覆盖全部已导入元数据。仅元数据部署保留元数据列表查询。

全量元数据过滤、分组或抽样请显式使用 `/works?search_scope=metadata`。物化
`author_works_index` 后，正向作者/ORCID 过滤在查询和元数据导出中均自动走高速路径。
索引不支持的条件明确报错，不自动切换范围。查询导出保留记录级稳定 ID 顺序（显式拒绝
`fold_versions=true`），并兼容已有导出计划与有效历史游标。

大规模版本处理使用受限关联集合统计和可落盘的反连接选样。自动审核保留
SQLite 持久化断点、内存保护和原有决策规则。已验收 rc10 关系版本通过精确
生产者兼容登记继续读取，升级软件无需重建索引或重新匹配。计数、分页和导出
仍按原始记录计算，不按版本组折叠。

[English](API-COVERAGE.md) · [文档导航](INDEX.zh-CN.md)

默认元数据 profile 提供源记录和引用关系。文本索引可选，当前内置示例为地球科学。

在自己的运行服务上读取 `/capabilities` 和 `/status`，确认支持的过滤条件、已索引实体、
已发布范围与 generation。`/docs` 提供可交互的路由说明。
官方风格路由不代表完整兼容官方 API。

| 查询 | 本地实现 | 覆盖边界 |
| --- | --- | --- |
| DOI／OpenAlex ID | 完整源记录查询，显式返回 DOI 歧义 | 已导入元数据，与文本索引独立 |
| 标题／摘要／关键词 | Manticore 词法全文字段 | 仅已发布论文索引；首个 profile 为广义地学 |
| 论文中的作者姓名 | 作者姓名文本搜索与论文过滤 | 已发布范围内的论文 |
| Topic／来源名称 | 独立名称索引和 ID 过滤 | 仅该 build 包含的实体，其他目录可能尚未构建 |
| 作者／机构名称 | 可选且经过验收的目录，包含别名和关联文献入口 | 示例中为地学关联作者及全部已导入机构；标识符仍可解析已导入元数据 |
| 批量论文导出 | 查询或 DOI／ID 清单，API／CLI／网页输出 JSONL.gz、CSV 和 DOI／ID 清单 | 固定数据／索引版本，分块回执、取消／恢复；不自动下载 PDF 或展开引用目标 |
| 年份、OA、来源／Topic／作者 ID 及组合 | 已支持的索引过滤；元数据路由支持相应源字段条件 | 以 capabilities 为准，任意 JSON 条件并不都有索引 |
| 参考文献（references） | 将源 `referenced_works` 正向引用展开为记录 | 报告未解析目标，不推断补齐空源数组 |
| 被引文献（citations） | 从导入参考文献构建反向边 | 完整性受快照覆盖和时间限制 |
| 相关文献（related works） | 将源 `related_works` 展开为记录 | 不新增 embedding 或语义推荐计算 |
| 完整记录字段 | 保留源 JSON，支持字段选择 | 源信息缺失时仍然缺失 |

范围外论文如果已经导入元数据，仍能通过 DOI／ID 查询并出现在引用展开结果中，
即使它的标题不能在已发布地学索引中搜索。部分快照在发布后仍是不完整数据。
论文中的作者姓名检索与独立作者实体目录是两项能力。
预印本和正式发表记录保留各自原 ID，不自动跨记录合并。可选 [arXiv 来源](ARXIV.zh-CN.md) 增加唯一精确 DOI 关联、独立检索及发表版优先详情。

不承诺官方线上排序、实时更新、全部过滤／聚合条件、所有实体名称索引或全学科文本搜索。
Parquet 导入、实时删除／合并应用和外部 A/D 图谱写入不属于社区核心候选版。
词法文本索引不是向量索引；源参考文献缺失也不等于论文真实没有参考文献。

检索增补和导出契约见[检索与导出](SEARCH-EXPORT.zh-CN.md)。
实体名称仅在新增目录通过验收并发布后可检索；标识符查询保持对已导入数据的覆盖。

小型来源词表无需文本索引即可按名称浏览；层级选择和文献导航复用现有作品过滤。见[实体目录](DIRECTORIES.zh-CN.md)。出版商／资助方／项目名称扩展仍为 M2 后续任务。

[版本关联](VERSIONS.zh-CN.md) — `/v1/works/{id}/version-group`, `/v1/version-groups/{group_id}`; `/status.version_groups`, `/capabilities.version_groups`.
