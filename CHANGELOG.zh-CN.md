# 变更记录

[English](CHANGELOG.md) · [文档导航](docs/INDEX.zh-CN.md)

## 版本演进与核心差异总览（`v0.1.0` → `v1.0.0`）

| 版本 | 里程碑定位 | 数据与索引范围 | 版本合并与引用处理 | 核心接口与检索特点 |
| --- | --- | --- | --- | --- |
| **v1.0.0** | 社区功能完备稳定收尾版：引文网络、`overlay_only` 与五工作区 UI | 完全复用冻结 `oa_full_*`、封存 `oa_mc_*`、衍生表与 `oa_overlay`（零重建） | 零重索引只读引文脉络子图（`record`/`group` 切换与邻居互引边） | `GET /v1/works/{work_id}/citation-network`、`overlay_only=true`、严格 CSP 五大工作区前端（双主题、纯 SVG 引文图谱、可配置 `ui` 品牌与外部馆藏入口、可读 Overlay 水位线表格） |
| **v0.9.0** | 永久可压缩增量 Overlay 与闭环注入 | 冻结 `oa_full_*` 与封存 `oa_mc_*` 零改动；独立 `oa_overlay` + `oa_overlay_works_rt`（高位 `docid >= 2^60`） | 显式 `OVL:doi:`/`OVL:arxiv:` 标识、自动 `OVL -> W` 晋升与别名重定向、底库旧 ID 零重复抑制 | Fail-Closed `X-Ingest-Key` 异步 `/v1/overlay/{batches,records,compact,status}`、单写者 `overlay-worker` 与 CLI、`scheme=arxiv`、按需 `lithub_enrichment` 虚拟字段、`?include_overlay=false`、Web UI Overlay／ESKS／全文徽章 |
| **v0.8.2** | Web 科研检索与分析工作台专项升级 | 完全复用 v0.8.0/v0.8.1 元数据、索引与衍生表（零重建） | 一键引用复制栏、纯 SVG `counts_by_year` 趋势图、按需 `/citation-counts` 核验、学者工作区 Top 10 折叠代表作 | 原生 ES Module 模块化（`app.js`/`ui_format.js`/`ui_state.js`/`ui_tools.js`）、已选条件胶囊标签、实体消歧浮层、内联摘要预览、批量查询／书目匹配／收藏历史／`/metrics` 监控工作台 |
| **v0.8.1** | 配置运维加固、Agent 高并发优化与 v0.8 收口 | 完全复用 v0.8.0 元数据、索引与衍生表（零重建） | 导出虚拟字段增强、Web UI 折叠/`scope=group`/诊断徽标 | 配置/Manifest/热点 LRU 缓存、`manticore_broad_threads` 可调、`per_worker_concurrency`、`GET /metrics`、读写分级保护、无状态自愈、`oa index`/`oa config audit`/`oa state prune` |
| **v0.8.0** | 检索层版本折叠与全库作者高速路由 | 4.92 亿 `author_works_index` + 7,685 万统一 `work_dedup_citations` + 223 万 `work_group_rank` | `search_folding=true`、作者全局折叠、按 `group_cited_by_groups:desc` 排序、全地学统一施引去重 | 根治跨学科全库作者 504（`<0.3s`）、消除高被引预印本 Top-N 截断与 20% 口径倒挂 |
| **v0.7.x** (`0.7.0`–`0.7.3`) | 衍生版本组指标与批量检索增强 | 物化 `group_metrics`（110.7 万组）、`author_works_index`、`work_dedup_citations` | 边级精确去重 `group_cited_by_count` / `group_cited_by_groups`、代表版本选优纠偏、`scope=group` | `POST /v1/authors/batch`、`/v1/authors` `institution`/`country`/`affiliation_search`、独立 `title_equal` 提速、`select` 支持 `version_group_summary`/`citation_counts_summary`/`doi_conflict`/`preprint_warning` |
| **v0.6.0** | 稳定本地检索与有界全地学版本匹配 | 4.92 亿元数据 + 7,685 万地学 Manticore + 265 万 arXiv + 全地学 `b017` 版本组 | 保守自动匹配（`automatic-bibliographic-v1`），保持单条记录计数（`search_folding=false`） | `/works` 默认走已发布索引、显式 `search_scope=metadata`、可落盘 ANTI JOIN 选样、arXiv 行号回读校验 |
| **v0.5.0** | 独立可恢复版本关联体系 | 地学分层试跑 + 全量 arXiv 精确种子 | 独立关系 release、版本组 API 与网页切换、原始记录与参考文献不改写 | `/v1/works/{id}/version-group`、`/v1/version-groups/{id}`、版本组 JSON 下载 |
| **v0.4.0–v0.4.1** | 可选 arXiv 来源与小型实体目录 | Kaggle arXiv（2010+）+ 导入元数据小型目录 | 精确 DOI 关联 arXiv ↔ OpenAlex、已确认发表版优先展示 | `/v1/arxiv/works`、`/v1/arxiv/lookup`、学科层级筛选与小型目录浏览 |
| **v0.3.0–v0.3.2** | 稳定本地检索、实体目录与持久化导出 | Manticore 地学文献 + 2,881 万作者 + 12.1 万机构 | 保持独立记录语义，未合并版本 | 固定版本持久导出（`JSONL.gz`/`CSV`/`DOI`/`ID`）、显式免密 `auth_required: false`、响应式网页 |
| **v0.1.0–v0.2.0rc1** | 本地 OpenAlex 快照基线与社区化拆分 | ClickHouse 全量元数据 + 引用边 + 可选 Manticore | 无 | 核心 `/v1/*` 与官方风格路由、MIT 社区架构、Linux x86_64/ARM64 原生引擎 |

---

## v1.0.0（2026-12-21）

- **社区功能完备稳定收尾里程碑**（零重建、无需重启 ClickHouse/Manticore）：
  - **只读有界引文网络（`GET /v1/works/{work_id}/citation-network`）**：返回中心文献、按影响力或年份排序的前驱参考文献、施引文献及子图内部邻居互引边（支持 `scope=record|group`、`sort=impact|recent`、`include_overlay`、`include_lithub`）。
  - **仅 Overlay 增量查询与浏览（`overlay_only=true`）**：`/v1/works` 与 `/works` 支持仅查 `oa_overlay_works_rt` 或直接按最近更新浏览 `oa_overlay.overlay_works`。
  - **五大工作区严格 CSP Web 界面与可配置实例品牌**：文献检索（`/?query=...` 深链自动执行、三态数据口径切换）、纯 SVG 交互式引文网络（`ui_network.js`、`ui_charts.js`、`ui_icons.js`）、学者与实体名录、批量工作台与持久导出、数据底座与可读增量水位线监控；社区默认采用中性 `OpenAlex Local` 品牌，并支持通过 `config/local.json` 的 `ui.*` 配置专属品牌与可选外部馆藏互跳。

## v0.9.0（2026-12-16）

- **永久可压缩增量 Overlay（`oa_overlay` + `oa_overlay_works_rt`）**：
  - 冻结历史代次（`oa_full_*`）、已封存 Manticore 分段（`oa_mc_*`）及 `projection-compatibility.json` 逐字节不动，持续承接快照后文献增量与语料侧表。
  - 新增独立于 `auth_required` 的 Fail-Closed `X-Ingest-Key` 异步 HTTP 注入接口（`POST /v1/overlay/batches`、`POST /v1/overlay/records`、`GET /v1/overlay/batches/{job_id}`、`POST /v1/overlay/compact`、`GET /v1/overlay/status`），强制 `allowed_handoff_roots` 白名单防穿越/符号链接逃逸、SHA-256 验签与 `.jsonl.zst` / `.jsonl.gz` / `.jsonl` 流式读取（新增 `zstandard>=0.22,<1`）。
  - 新增 `manage.py` 托管单写者 `overlay-worker` 与共享写锁的离线 CLI（`oa overlay-ingest`、`oa overlay-compact`、`oa overlay-status`）。
  - 统一归一化 5 类上游增量（`openalex_api`、`crossref_api`、`eartharxiv_osf`、`hf_daily_papers`、`arxiv_oai`）与原生 OpenAlex JSON；无 `W` 号论文使用显式 `OVL:doi:` / `OVL:arxiv:` 标识，后续正式 `W...` 到达时自动合并晋升、删除 Manticore 旧文档并写入 `overlay_id_aliases` 别名重定向。
  - 通过单次多表 Manticore 联合查询（高位 `docid >= 2^60` + `suppressed_base_ids` `must_not`）默认将 Overlay 并入 `/works`、`/v1/works`、`/v1/works/lookup`（新增 `scheme=arxiv`）、`/v1/works/batch`、`/v1/works/{id}`、`/works/{id}` 与 `/v1/arxiv/lookup` 回查，并支持 `?include_overlay=false` 显式回退纯冻结底库。
  - 将 `lithub_enrichment` 加入 `VIRTUAL_WORK_FIELDS`（`?select=...,lithub_enrichment` 或 `?include_lithub=true`），保持默认 OpenAlex JSON 100% 纯净，并在严格 CSP Web UI 展示 Overlay 鲜度、ESKS 学科标签与全文就绪徽章。

## v0.8.2（2026-12-13）

- **Web 界面架构与科研工作台专项升级**（零外网 CDN、零 Node 构建链、严格 CSP 合规）：
  - 将单行压缩静态脚本重构为原生 ES Module（`app.js`、`ui_format.js`、`ui_state.js`、`ui_tools.js`）与模块化 `app.css`。
  - 紧凑单行吸顶顶栏、可单独移除的已启用筛选条件标签、作者／机构／Topic／期刊自定义消歧候选浮层、结果卡片关键词 `<mark>` 高亮、内联摘要展开、一键复制 DOI／BibTeX、骨架屏、耗时显示与 `/` 快捷键。
  - 详情阅读区新增跨实体浏览面包屑返回、BibTeX／APA／RIS／DOI／ID 一键引用复制栏、纯 SVG `counts_by_year` 年度被引趋势图与按需 `/citation-counts` 本地实时核验、结构化开放获取／PDF 链接卡片，以及学者工作区（KPI、全库 `metadata` 入口与按需加载 Top 10 代表作）。
  - 新增科研工作台抽屉：集成批量标识查询（`POST /v1/works/batch` 与 `/v1/authors/batch`）、参考文献书目匹配（`POST /v1/references/match`）、`localStorage` 收藏夹与检索历史，以及 `/status` + `/capabilities` + `/metrics?format=json` 实时服务监控面板。

## v0.8.1（2026-12-13）

- **服务配置治理与运维管理加固**：
  - `disk-emergency` 默认仅停止后台写任务与导出 worker 并写入 `var/run/resource-alerts.json`，绝不自动停在线 ClickHouse/Manticore/API（`disk_emergency_stop_engines: false`）。
  - 全 profile 强制 `workspace.claim()` 防脑裂；状态文件记录 `app_version` 实现 `version_drift` 检查；`cpu_affinity` 与可用核集动态求交集安全降级。
  - 无状态服务（`api`、`export-worker`、`monitor`）支持有界退避自愈，有状态引擎与批处理任务坚持失败即停。
  - `manticore_runtime.py` 默认关闭 `query_log` 并加 `SIGUSR1` 日志轮转（`manticore_engine.py` 逐字节不变）；`diagnostics.py` 改采 Manticore 指标；ClickHouse 缓存/读内存参数及 `monitor` 扫盘间隔开放配置。
  - CLI 新增 `oa index {author-works,group-metrics,dedup-citations,group-rank} {build,status}`、`oa config audit`、`oa state prune [--apply]`，并在 `oa doctor` 增加 `RLIMIT_NOFILE` 与版本漂移检查。
- **Agent 高并发优化与可观测性**：
  - 新增线程安全 `cached_config()`、2 秒 Manifest 缓存及有界不可变热点 LRU（详情、DOI/ORCID 解析、引用计数与版本群）。
  - 开放 `manticore_broad_threads` / `manticore_authorship_threads` 配置及显式 `per_worker_concurrency` 软过载护栏（`429 Retry-After: 1`）。
  - 新增零依赖 `GET /metrics`（Prometheus + JSON）与 `SLOW_REQUEST` 慢查询日志。
- **v0.8 端到端收口**：
  - 修复 `exports.py` 虚拟 `select`/CSV 列增强与 `metadata` 作者导出 `author_works_index` 快路径，明确 `fold_versions` 导出契约。
  - Web UI 接入 `search_scope=metadata`、`fold_versions`、`group_cited_by_groups:desc`、去重/诊断徽标、详情页 `scope=record|group` 切换及作者 `country`/`affiliation_search` 筛选。

## v0.8.0（2026-12-09）

- **检索层版本折叠与按组被引排序（`search_folding=true`）**：
  - 基于 `members` + `group_metrics` 物化轻量级 `{versions_db}.work_group_rank`（223 万条分组文献记录）。
  - `/works` 与 `/v1/works` 双路由统一支持 `fold_versions=true` 以及 `sort=group_cited_by_groups:desc|asc`、`group_cited_by_count:desc|asc`、`dedup_cited_by_groups:desc|asc`。
  - 作者过滤查询在 ClickHouse 内先跨该学者**全部文献**完成全局版本折叠与去重被引排序，再切分 Top-N（零截断）；全文检索采用有界扩大候选窗口 + 折叠 + 重排，解决高被引预印本对应的低被引正式版被截断问题。
  - `/status` 正式汇报 `search_folding: true`、`search_folding_mode: "exact_author_and_windowed_search"`、`group_metrics_ready` 与 `unified_dedup_citations_ready`。
- **零索引重建**：完全复用既有 7,685 万 Manticore 封存段；原始 OpenAlex JSON 与 schema-1/schema-2 生产签名逐字节不变。

## v0.7.3（2026-12-09）

- **全地学 7,685 万篇统一施引去重口径**：
  - 新增可断点续跑的 ClickHouse 构建模块 `openalex_api/work_dedup_metrics.py`（`{versions_db}.work_dedup_citations`），为全部 7,685 万地学文献（无论是否进组）统一计算 `local_cited_by_count`、`dedup_cited_by_groups` 与 `citing_dedup_reduction`。
  - 彻底消除此前“进组文献施引去重、未进组文献未去重”导致的 20% 引用口径倒挂问题。
  - 在 `citation_counts_summary` 与 `/v1/works/{id}/citation-counts` 统一暴露 `dedup_cited_by_groups` 与 `citing_dedup_reduction`。

## v0.7.2（2026-12-09）

- **`search_scope=metadata` 作者查询直连 `author_works_index` 高速路径**：
  - 在 `{db}.author_works_index` 上直接完成过滤、计数与排序，仅回源 `per_page` 条 JSON，将跨学科作者全库查询（`/works?search_scope=metadata&filter=authorships.author.id:...`）从 15 秒 504 超时降至 `< 0.3s`。
  - 组合额外元数据条件时自动降级为字面 `id IN (...)` 主键预过滤。

## v0.7.1（2026-12-08）

- **批量投影契约补齐与 `/capabilities` 能力声明更新**：
  - `/v1/works/batch`、`/v1/works/{id}`、`/v1/works` 与 `/works` 的 `select` 新增 `citation_counts_summary`，并在 `version_group_summary` 补全 `state`、`relation_type`、`members` 与 `citing_dedup_reduction`。
  - `/v1/authors` 支持 `filter=country:XX`（经已发布 12.1 万机构目录映射国家码）。
  - 官方风格 `/works` 接入 `fold_versions=true`；`/capabilities` 同步声明批量接口、作者过滤、虚拟字段与 `author_works_index_ready`。
  - 新增 ClickHouse 原生分段构建模块 `openalex_api/author_works_index.py`（覆盖全量 4.92 亿文献）。

## v0.7.0（2026-12-07）

- **衍生版本组指标与代表版本选优修正（`openalex_api/version_metrics.py`）**：
  - 物化 `{versions_db}.group_metrics`，提供边级精确去重 `group_cited_by_count`（`COUNT(DISTINCT citing)`）、施引组去重 `group_cited_by_groups` 与去重参考文献数 `group_referenced_works_count`。
  - 修正代表版本选优规则（`choose_preferred`），优先选择无 `doi_conflict` 与 `preprint_warning` 的正式期刊发表版，并保留 `original_preferred_openalex_id`。
  - 新增零外调书目诊断字段 `doi_conflict` 与 `preprint_warning`。
  - `/v1/works/{id}/citations`、`/references`、`/citation-counts` 支持可选 `scope=group`（默认 `record`）；`/v1/works` 支持可选 `fold_versions=true`。
- **作者批量点查、单位过滤与独立 `title_equal` 超时修复**：
  - 新增 `POST /v1/authors/batch`（1–100 个 OpenAlex Author ID 或 ORCID，统一返回 HTTP 200 及逐项状态）。
  - `/v1/authors` 支持 `filter=institution:I...`（映射到 `current_institution`）与 `affiliation_search=...`。
  - 为独立 `title_equal` 查询与导出自动补充 `name` 词法预过滤，根治 15 秒 504 超时。
- **包含 v0.6.0 后的维护更新**：
  - 针对 `var/versions-retired.json` 登记的已退役关系版本返回 HTTP 410。
  - 新增完整中英文 HTTP API 参考文档（`docs/API-REFERENCE.md` / `docs/API-REFERENCE.zh-CN.md`）。

## v0.6.0

- 文献查询默认索引范围，与导出一致；全量元数据改为显式模式。
- 有界进度统计、可落盘选样与 rc10 精确读取兼容。
- 支持免密远端验收，整理双语稳定版文档。
- 继续复用现有索引和已验收关系版本。

## 0.5.0 — v0.5.0

- 新增独立、可恢复并冻结输入的版本关联 release，以及确定性地学分层试跑。
- 复用 arXiv 精确确认种子，重复 DOI、标题相似及冲突、更正等关系保留待审。
- 新增版本组 API、证据、命中与展示标记、手动版本切换及版本组 JSON 下载。
- 保留原始元数据、引用关系、既有索引、分页和勾选／查询导出语义。

## 0.4.1 — v0.4.1

- 两种 API 路由无需文本索引即可浏览已导入小型实体名称。
- 网页增加学科层级选择、词表候选、保存查询及目录到文献导航。
- 复用已发布作品过滤和导出计划，保留 OpenAlex／arXiv 索引及来源出处。

## 0.4.0 — v0.4.0

- 增加可选 Kaggle arXiv 导入、字段出处、可恢复精确版本关联及独立来源存储／索引验收。
- API／网页支持独立来源检索、已确认发表版优先详情，并复用现有 worker 导出固定来源结果。
- 继续复用 OpenAlex 索引；来源发布与软件升级分别显式执行。

## 0.3.2 — v0.3.2

- 收敛响应式检索界面，补充筛选重置／启用提示和导出勾选数量。
- 明确快照参考列表缺失与查询故障的区别，保留未解析目标 ID。
- 展示实际服务版本，同步中英文项目状态与维护文档。
- 复用现有元数据／索引，API 查询语义与默认认证不变。

## 0.3.1 — v0.3.1

- 新增显式 `auth_required: false` 内部免密模式；默认仍开启认证，拒绝无效配置类型。
- 网页自动免密连接，导出轮询／下载同样支持；status、capabilities 和 OpenAPI 反映认证策略。
- 保留请求限制及匿名限流计数，复用已有数据、密钥和索引。

## 0.3.0 — v0.3.0

- 将已验收的检索／导出实现收敛为本地服务稳定版；应用代码只变更版本声明。
- 复用现有元数据、引用与已发布索引，固定当前 API 行为，官方能力扩展保持可选。

- 补齐中英文读者指南、共同术语、流程图与文档导航。
- 增加 Agent 开发指令、实现导航及持久状态／验证契约。
- 明确内部／社区共用安装包，单独记录上线后容量与隔离验收结果。

## 0.3.0rc1 — v0.3.0-rc.1

- API、CLI 和网页支持固定数据版本的持久论文导出：JSONL.gz、CSV、DOI／ID 清单；含分块哈希、取消、检查点恢复和独立 worker。
- 全部已导入机构与地学关联作者目录增量构建，复用已发布论文分段；支持并行作者归属提取、快照／重放和显式验收／发布。
- 网页增加作者身份、机构和语言筛选、实体关联文献、查询 URL 和批量勾选。
- 增加独立地学书目回归和查询／导出混合验收；原生端到端覆盖目录发布与导出下载。
- 可恢复的作者／机构到论文候选映射加速查询和导出的必需身份过滤，保留原署名谓词；过大、否定或可选条件保留完整扫描。
- 大身份候选通过同一 Manticore HTTP SQL 入口强制 docid 查找，保留原生计数和翻页 token。
- 标识符批量解析避免逐记录查询。受监督服务分离源码与 workspace；只读接入的新导出写入自己的 workspace。

## 0.2.0rc1 — v0.2.0-rc.1

- 持久 Manticore 表导入支持带点的快照父路径；使用临时路径别名，不改快照内容和索引布局。
- 移除 `oa snapshot plan/download`，快照由用户按指引获取；`snapshot verify` 仍只操作本地输入。
- 默认 pipeline profile 改为 `metadata`；已有地学计划恢复需 `--profile earth_sciences`。`engines ensure --search` 显式选择 Manticore。
- 从内部基线提取社区版，采用新的公开历史。
- MIT 许可、贡献文档、源码／数据分离策略。
- 分离安装代码、打包规则和本地 workspace。
- 用户自行下载快照的指引，以及本地新旧 JSONL 适配。
- 默认纯元数据处理，地学文本索引为显式可选示例。
- 固定哈希的 Linux amd64／arm64 原生引擎与离线缓存。
- 可恢复元数据处理，可选地学集合、索引及验收。
- 源数据派生查询／负载检查，以及隔离空引擎恢复。
- 明确兼容范围内的已发布部署受控只读接入。
- 合成原生端到端 CI，不声称完整生产对齐。

候选范围已冻结，保留既有元数据与检索布局；内部 `0.1.0` 不会自动升级。
既有索引仅在通过注明的投影／版本检查后复用。
受支持命令与边界见[发布与运维](docs/RELEASE.zh-CN.md)。
