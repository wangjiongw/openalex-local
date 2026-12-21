# 永久可压缩增量 Overlay（`v0.9.0`）

[English](OVERLAY.md) · [文档导航](INDEX.zh-CN.md) · [API 使用手册](API-REFERENCE.zh-CN.md)

可选的永久增量 Overlay 允许运维人员保持已导入的 OpenAlex 快照代次（`oa_full_<generation>`）
以及已封存的 Manticore 检索分段完全冻结、只读不改，同时持续接收上游采集器（例如 `lithub`）
推送的快照后增量元数据与语料增值侧表。

## 1. 架构与隔离不变量

- **冻结底库零改动：** 既有 `oa_full_*` ClickHouse 表、`oa_mc_*` Manticore 分段、
  `projection-compatibility.json` 与历史导出计划均不会被改写或重建。
- **独立 ClickHouse 库（`oa_overlay`）：** 维护 `overlay_works`、`overlay_identifiers`、
  `overlay_id_aliases`、`overlay_lithub_enrichment`、`overlay_suppressed_base_ids`、
  `overlay_batches` 与 `overlay_watermarks`（核心状态表采用 `ReplacingMergeTree(updated_seq)`，
  审计回执采用 `MergeTree`）。
- **单次原生多表 Manticore 联合检索（`oa_overlay_works_rt`）：** 与当前活跃检索 build
  使用相同的物理布局（`native_v2` 或 `legacy`），所有 Overlay 文档分配确定性高位 `docid`
  （落在 `[2^60, 2^61)`，永不与 `< 2^50` 的底库 `W<n>` 冲突）。当 Overlay 覆盖了底库已有
  `W<n>` 时，将 `n` 写入 `overlay_suppressed_base_ids`，联合查询自动附加 `must_not` 抑制旧版，
  从而保持精确总数、全局 BM25 排序与原生 scroll 游标。
- **侧表零索引膨胀：** `lithub_enrichment`（学科分类标签、语料/全文可用状态、概览/总结标记、
  按年发布版本）仅写入 `oa_overlay.overlay_lithub_enrichment`，不复制 Manticore 文档。

## 2. 显式非 OpenAlex ID 与 `OVL -> W` 自动晋升

- 已带正式 OpenAlex ID（`W...`）的文献原样保留该 ID。
- 尚未进入 OpenAlex 的新文献（如最新 Crossref DOI、arXiv 或预印本增量）分配确定性显式 ID：
  `OVL:doi:<规范化_doi>` 或 `OVL:arxiv:<基础_arxiv_id>`，绝不伪造 `W` 号。
- 当后续批次为同一 DOI 或 arXiv ID 带来正式 `W...` 时，单写者 worker 自动合并缺失字段、
  墓碑化旧 `OVL:...` 记录、从 Manticore `oa_overlay_works_rt` 删除旧文档，并在
  `overlay_id_aliases` 登记 `OVL:... -> W...`。历史收藏或旧链接上的 `OVL:...` 查询会自动透明
  解析到正式 `W...`。

## 3. Fail-Closed 独立写入鉴权与配置

Overlay 写入接口**默认关闭**，并且独立于全局只读 `auth_required` 开关，始终强制
**Fail-Closed `X-Ingest-Key` 鉴权**。即使内部只读部署设置了 `auth_required: false`，所有
`/v1/overlay/*` 写入与作业查询接口仍严格执行：

- `overlay.enabled` 为 `false` 或 `overlay.ingest_api_keys` 为空时，统一返回 `HTTP 503`；
- 缺少或提供错误 `X-Ingest-Key` 时，统一返回 `HTTP 401`；
- 验签通过后异步落盘不可变作业队列（`var/overlay/jobs/<job_id>/`）并返回 `HTTP 202`。

在本地工作空间 `config/local.json`（权限 `0600`，绝不提交入库）配置如下块：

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

清单入库会校验 `manifest_path` 及其引用的 `records_file` 真实路径严格位于
`allowed_handoff_roots` 白名单目录内（拒绝路径穿越与符号链接逃逸），并校验 manifest 与
records 文件的 SHA-256 摘要。数据文件支持 `.jsonl.zst`、`.jsonl.gz` 与 `.jsonl`。

## 4. HTTP 接口契约

| Method | 路由 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| `POST` | `/v1/overlay/batches` | `X-Ingest-Key` | 提交白名单内的 `HANDOFF_MANIFEST.json`（`batch_kind` 为 `meta_delta` 或 `lithub_enrichment`，支持 `expected_sha256`、`idempotency_key`）→ `202` |
| `POST` | `/v1/overlay/records` | `X-Ingest-Key` | 直推 `1..200` 条 JSON 记录（受 `1 MiB` POST 体上限约束）→ `202` |
| `GET` | `/v1/overlay/batches/{job_id}` | `X-Ingest-Key` | 轮询作业状态（`queued` / `running` / `committed` / `failed`）与入库计数 |
| `POST` | `/v1/overlay/compact` | `X-Ingest-Key` | 触发 `OPTIMIZE TABLE ... FINAL` 与 Manticore `FLUSH RAMCHUNK` / `OPTIMIZE` → `202` |
| `GET` | `/v1/overlay/status` | 常规读鉴权 | 查询 Overlay 就绪态、文献/侧表计数、各来源 watermark 与 worker 状态 |

## 5. 查询可见性与 `lithub_enrichment` 虚拟字段

- **默认合并可见：** Overlay 提交新文献后，`/works`、`/v1/works`、`/v1/works/lookup`
  （新增 `scheme=arxiv`）、`/v1/works/batch`、`/v1/works/{id}`、`/works/{id}` 以及
  `/v1/arxiv/lookup`（Overlay 回查）均自动包含 Overlay 增量。
- **显式回退纯冻结底库：** 在文献查询/详情路由传 `?include_overlay=false`（或在 `/works`
  使用 `?search_scope=metadata`）即可严格回到纯冻结历史快照视图。
- **专属增量浏览与检索（`overlay_only`）：** 在 `/v1/works` 或 `/works` 传
  `?overlay_only=true` 可仅针对 `oa_overlay_works_rt` 执行增量检索，或在无关键词时直接按最新入库顺序流式浏览
  `oa_overlay.overlay_works`（不可与 `include_overlay=false` 同时传入）。
- **保持默认 OpenAlex JSON 纯净：** `lithub_enrichment` 归属 `VIRTUAL_WORK_FIELDS`，默认
  响应绝不混入非标准字段；按需通过 `?select=id,title,lithub_enrichment` 或 `?include_lithub=true`
  获取。

## 6. 单写者 Worker、离线 CLI 与零停引擎回滚

启动托管的单写者后台服务（独占 `var/run/overlay-writer.lock`）：

```bash
./oa start overlay-worker
./oa overlay-status
```

离线等价 CLI 命令（与 `overlay-worker` 共享同一写锁互斥）：

```bash
./oa overlay-ingest --manifest /path/to/HANDOFF_MANIFEST.json
./oa overlay-compact
./oa overlay-status
```

**回滚说明：** 由于 `oa_overlay` 与 `oa_overlay_works_rt` 与 `oa_full_*`、`oa_mc_*` 完全隔离，
如需将软件回滚到上一版本（如 `v0.8.2`），仅需停止 `overlay-worker`、切回旧版运行时并重启
`monitor` / `api` / `export-worker`，运行中的 ClickHouse 与 Manticore 均无需重启。
