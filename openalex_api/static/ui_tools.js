/**
 * OpenAlex Local Research Workbench (Batch Lookup, Reference Matcher, Saved Basket & History,
 * Persistent Exports, Service Monitor) & Data Foundation Observability View.
 * Strict CSP: zero external dependencies, zero innerHTML, zero inline styles.
 */
import { renderDonutWidget, renderProgressBar } from "./ui_charts.js?v=1.0.0";
import {
  buildLithubLinks,
  button,
  cleanDoi,
  copyText,
  fmt,
  formatBibtex,
  node,
  safeLink,
  shortId,
} from "./ui_format.js?v=1.0.0";
import {
  addManyToBasket,
  clearBasket,
  clearSearchHistory,
  getBasket,
  getSearchHistory,
  removeFromBasket,
} from "./ui_state.js?v=1.0.0";

function chunk(arr, size) {
  const out = [];
  for (let i = 0; i < arr.length; i += size) out.push(arr.slice(i, i + size));
  return out;
}

function downloadBlob(content, filename, mime) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }));
  const a = node("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function csvEscape(v) {
  const s = v == null ? "" : String(v);
  const safe = /^[=+\-@]/.test(s.trimStart()) ? "'" + s : s;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

const SOURCE_LABELS = {
  arxiv_oai: "arXiv OAI 持续增量",
  crossref_api: "Crossref DOI 增量",
  crossref: "Crossref DOI 增量",
  eartharxiv_osf: "EarthArXiv / OSF 预印本",
  eartharxiv: "EarthArXiv / OSF 预印本",
  hf_daily_papers: "HuggingFace Daily Papers",
  openalex_api: "OpenAlex 增量同步",
  lithub_enrichment: "LitHub 馆藏与 ESKS 侧车",
};

export function initWorkbench(ctx) {
  const panel = document.getElementById("workbench-panel");
  const body = document.getElementById("workbench-body");
  const titleEl = document.getElementById("workbench-title");
  const exportPanel = document.getElementById("export-panel");
  if (!panel || !body) {
    return { open: () => {}, close: () => {}, refreshBadge: () => {}, activeTab: () => "batch" };
  }

  let currentTab = "batch";

  function syncTabs(tab) {
    currentTab = tab;
    document.querySelectorAll("[data-workbench-tab]").forEach(b => {
      const hit = b.dataset.workbenchTab === tab;
      b.classList.toggle("active", hit);
      b.setAttribute("aria-pressed", String(hit));
    });
    if (exportPanel) {
      exportPanel.hidden = tab !== "exports";
      if (tab === "exports") exportPanel.open = true;
    }
  }

  function close() {
    ctx.switchView?.("search");
  }

  document.getElementById("workbench-close")?.addEventListener("click", close);

  function refreshBadge() {
    const count = Object.keys(getBasket()).length;
    const badge = document.getElementById("basket-badge");
    if (badge) badge.textContent = count ? String(count) : "";
  }

  function open(tab = "batch", switchMainView = true) {
    if (switchMainView) ctx.switchView?.("workbench", false);
    syncTabs(tab);
    if (tab === "batch") renderBatch();
    else if (tab === "match") renderMatcher();
    else if (tab === "library") renderLibrary();
    else if (tab === "exports") renderExportsIntro();
    else if (tab === "monitor") renderMonitor();
  }

  function renderExportsIntro() {
    titleEl.textContent = "服务端持久导出任务（JSONL.gz / CSV / DOI / ID 清单）";
    body.replaceChildren(
      node(
        "p",
        "固定当前快照与索引生成版本，按稳定 ID 顺序在后台导出大规模文献集；支持随时取消、恢复及下载分片与校验清单（manifest.json）。",
        "muted small"
      )
    );
    ctx.refreshExports?.();
  }

  function renderBatch() {
    titleEl.textContent = "批量标识查询（DOI / Work ID / OVL / Author ID / ORCID）";
    body.replaceChildren();
    const controls = node("div", undefined, "wb-controls");
    const kindSel = node("select", undefined, "filter-select");
    kindSel.id = "wb-batch-kind";
    for (const [val, lbl] of [
      ["works", "文献批量查询（POST /v1/works/batch：DOI / W… / OVL:… / arXiv）"],
      ["authors", "学者批量查询（POST /v1/authors/batch：A… / ORCID）"],
    ]) {
      const opt = node("option", lbl);
      opt.value = val;
      kindSel.append(opt);
    }
    const textarea = node("textarea", undefined, "wb-textarea");
    textarea.placeholder =
      "每行粘贴一个 DOI、W-ID、OVL:...、arXiv ID 或 ORCID（自动按每批 100 条分片查询）\n例如：\n10.5194/gmd-9-3461-2016\nW2337225114";
    textarea.rows = 5;
    const runBtn = button("开始批量查询", null, "btn btn-primary");
    const statusLine = node(
      "p",
      "支持一次粘贴数百条标识，结果可直接复制 DOI/BibTeX、导出 CSV、转入引文网络或提交服务端持久导出。",
      "muted small"
    );
    const actionsBar = node("div", undefined, "detail-actions");
    const tableWrap = node("div", undefined, "wb-table-wrap");
    tableWrap.hidden = true;

    runBtn.addEventListener("click", async () => {
      const items = [...new Set(textarea.value.split(/[\r\n]+/).map(s => s.trim()).filter(Boolean))];
      if (!items.length) {
        statusLine.textContent = "请至少输入一条 DOI、文献 ID 或 ORCID。";
        return;
      }
      const kind = kindSel.value;
      const endpoint = kind === "works" ? "/v1/works/batch" : "/v1/authors/batch";
      let select =
        kind === "works"
          ? "id,doi,title,publication_year,type,authorships,primary_location,open_access,cited_by_count,biblio" +
            (ctx.status()?.version_groups?.group_metrics_ready ? ",citation_counts_summary,doi_conflict,preprint_warning" : "") +
            (ctx.status()?.overlay?.ready ? ",lithub_enrichment" : "")
          : "id,display_name,orcid,works_count,cited_by_count,last_known_institutions";
      runBtn.disabled = true;
      actionsBar.replaceChildren();
      tableWrap.replaceChildren();
      tableWrap.hidden = true;
      const rows = [];
      try {
        const batches = chunk(items, 100);
        for (let i = 0; i < batches.length; i++) {
          statusLine.textContent = `正在查询第 ${i + 1} / ${batches.length} 批（共 ${fmt(items.length)} 条）…`;
          const { data } = await ctx.request(endpoint, { select }, { identifiers: batches[i] });
          rows.push(...(data.results || []));
        }
        const foundRecs = rows.filter(r => r.status === "found" && r.results?.[0]).map(r => r.results[0]);
        const ambiguous = rows.filter(r => r.status === "ambiguous").length;
        const missing = rows.filter(r => r.status === "not_found").length;
        statusLine.textContent = `完成 ${fmt(rows.length)} 条：唯一命中 ${fmt(foundRecs.length)} · 歧义 ${fmt(ambiguous)} · 未找到 ${fmt(missing)}。`;

        if (foundRecs.length) {
          if (kind === "works") {
            actionsBar.append(
              button("复制命中 DOI", async () => {
                const dois = foundRecs.map(r => cleanDoi(r.doi)).filter(Boolean);
                await copyText(dois.join("\n"));
                ctx.toast(`已复制 ${fmt(dois.length)} 个 DOI`);
              }, "btn btn-sm"),
              button("复制全部 BibTeX", async () => {
                await copyText(foundRecs.map(formatBibtex).join("\n\n"));
                ctx.toast(`已复制 ${fmt(foundRecs.length)} 条 BibTeX`);
              }, "btn btn-sm"),
              button("下载本地 CSV", () => {
                const header = ["id", "elh_id", "doi", "title", "publication_year", "type", "cited_by_count", "source"];
                const lines = [
                  header.join(","),
                  ...foundRecs.map(r =>
                    [
                      r.id,
                      r.lithub_enrichment?.elh_id || "",
                      cleanDoi(r.doi),
                      r.title || "",
                      r.publication_year ?? "",
                      r.type || "",
                      r.cited_by_count ?? "",
                      r.primary_location?.source?.display_name || "",
                    ]
                      .map(csvEscape)
                      .join(",")
                  ),
                ];
                downloadBlob("\ufeff" + lines.join("\n"), "batch-works.csv", "text/csv;charset=utf-8");
              }, "btn btn-sm"),
              button("全部加入收藏夹", () => {
                const added = addManyToBasket(foundRecs);
                refreshBadge();
                ctx.toast(`已将 ${fmt(added)} 篇新文献加入收藏夹`);
              }, "btn btn-sm"),
              button("转入服务端持久导出", async () => {
                await ctx.createServerExport(foundRecs.map(r => r.id));
                open("exports", false);
              }, "btn btn-sm btn-primary")
            );
          } else {
            actionsBar.append(
              button("下载学者 CSV", () => {
                const header = ["id", "display_name", "orcid", "works_count", "cited_by_count", "institution"];
                const lines = [
                  header.join(","),
                  ...foundRecs.map(r =>
                    [
                      r.id,
                      r.display_name || "",
                      r.orcid || "",
                      r.works_count ?? "",
                      r.cited_by_count ?? "",
                      (r.last_known_institutions || []).map(x => x.display_name).filter(Boolean).join("; "),
                    ]
                      .map(csvEscape)
                      .join(",")
                  ),
                ];
                downloadBlob("\ufeff" + lines.join("\n"), "batch-authors.csv", "text/csv;charset=utf-8");
              }, "btn btn-sm")
            );
          }
        }

        const table = node("table", undefined, "wb-table");
        const thead = node("thead");
        const hr = node("tr");
        for (const h of ["输入标识", "状态", "命中结果", "操作"]) hr.append(node("th", h));
        thead.append(hr);
        const tbody = node("tbody");
        const stLabels = { found: "唯一命中", ambiguous: "存在歧义", not_found: "未找到" };
        for (const item of rows) {
          const tr = node("tr");
          tr.append(node("td", item.input, "mono-cell"));
          const badgeCls = item.status === "found" ? "badge badge-ok" : item.status === "ambiguous" ? "badge badge-warn" : "badge badge-neutral";
          const stTd = node("td");
          stTd.append(node("span", stLabels[item.status] || item.status, badgeCls));
          tr.append(stTd);
          const infoTd = node("td");
          const actTd = node("td");
          if (item.results?.length) {
            const first = item.results[0];
            if (first.lithub_enrichment?.elh_id) {
              const chip = node("span", first.lithub_enrichment.elh_id, "elh-chip");
              infoTd.append(chip, document.createTextNode(" "));
            }
            infoTd.append(
              document.createTextNode(
                (first.title || first.display_name || first.id) +
                  (first.publication_year ? ` (${first.publication_year})` : "") +
                  (item.results.length > 1 ? ` · 共 ${item.results.length} 个候选` : "")
              )
            );
            const rowActs = node("div", undefined, "detail-actions");
            rowActs.append(
              button("查看", () => ctx.loadDetail(kind, shortId(first.id)), "btn btn-xs btn-ghost")
            );
            if (kind === "works") {
              rowActs.append(
                button("引文图谱", () => ctx.openCitationNetwork?.(shortId(first.id)), "btn btn-xs btn-ghost")
              );
            }
            actTd.append(rowActs);
          } else {
            infoTd.textContent = "—";
            actTd.textContent = "—";
          }
          tr.append(infoTd, actTd);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        tableWrap.append(table);
        tableWrap.hidden = false;
      } catch (err) {
        statusLine.textContent = "批量查询失败：" + err.message;
      } finally {
        runBtn.disabled = false;
      }
    });

    controls.append(kindSel, textarea, runBtn);
    body.append(controls, statusLine, actionsBar, tableWrap);
  }

  function renderMatcher() {
    titleEl.textContent = "参考文献书目匹配（POST /v1/references/match）";
    body.replaceChildren();
    const controls = node("div", undefined, "wb-controls");
    const textarea = node("textarea", undefined, "wb-textarea");
    textarea.rows = 5;
    textarea.placeholder =
      "每行一条参考文献，支持纯标题 / DOI，或用竖线分隔：标题 | 作者 | 年份 | DOI（自动按 20 条分批）\n例如：\nFengWu: Pushing the Skillful Global Medium-Range Weather Forecast | Bi | 2023";
    const runBtn = button("开始匹配", null, "btn btn-primary");
    const statusLine = node("p", "唯一精确 DOI 可直接确认；标题/作者候选排序分未校准，请人工核对。", "muted small");
    const outWrap = node("div", undefined, "wb-list");

    runBtn.addEventListener("click", async () => {
      const lines = textarea.value.split(/[\r\n]+/).map(s => s.trim()).filter(Boolean);
      if (!lines.length) {
        statusLine.textContent = "请至少粘贴一条参考文献。";
        return;
      }
      const refs = lines.map(line => {
        if (line.includes("|")) {
          const [title, author, year, doi] = line.split("|").map(x => x.trim());
          const obj = {};
          if (title) obj.title = title;
          if (author) obj.author = author;
          if (year && /^\d{4}$/.test(year)) obj.year = Number(year);
          if (doi) obj.doi = doi;
          return obj;
        }
        if (/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)?10\.\d{4,9}\//i.test(line)) {
          return { doi: line };
        }
        return { title: line };
      });
      runBtn.disabled = true;
      outWrap.replaceChildren();
      try {
        const results = [];
        const batches = chunk(refs, 20);
        for (let i = 0; i < batches.length; i++) {
          statusLine.textContent = `正在匹配第 ${i + 1} / ${batches.length} 批…`;
          const { data } = await ctx.request("/v1/references/match", { search_scope: "available" }, { references: batches[i] });
          results.push(...(data.results || []));
        }
        statusLine.textContent = `已完成 ${fmt(results.length)} 条参考文献匹配（标题候选为未校准词法排序分）。`;
        results.forEach((entry, idx) => {
          const card = node("article", undefined, "wb-card");
          const head = node("div", undefined, "wb-card-head");
          head.append(
            node("strong", `#${idx + 1} ${lines[idx].slice(0, 100)}`),
            node(
              "span",
              entry.status,
              entry.status === "matched" ? "badge badge-ok" : entry.status === "ambiguous" ? "badge badge-warn" : "badge badge-neutral"
            )
          );
          card.append(head);
          if (entry.match) {
            const m = entry.match;
            const row = node("div", undefined, "wb-cand");
            row.append(
              button(`${m.title || m.id} (${m.publication_year || "—"})`, () => ctx.loadDetail("works", shortId(m.id)), "title-button"),
              button("引文图谱", () => ctx.openCitationNetwork?.(shortId(m.id)), "btn btn-xs btn-ghost")
            );
            card.append(row);
          } else if (entry.candidates?.length) {
            for (const cand of entry.candidates.slice(0, 3)) {
              const w = cand.work || {};
              const row = node("div", undefined, "wb-cand");
              row.append(
                button(`${w.title || w.id} (${w.publication_year || "—"})`, () => ctx.loadDetail("works", shortId(w.id)), "title-button"),
                node("span", `未校准分 ${Number(cand.score || 0).toFixed(2)} · ${cleanDoi(w.doi) || shortId(w.id)}`, "muted xsmall")
              );
              card.append(row);
            }
          } else {
            card.append(node("p", "未找到满足条件的候选记录。", "muted small"));
          }
          outWrap.append(card);
        });
      } catch (err) {
        statusLine.textContent = "匹配失败：" + err.message;
      } finally {
        runBtn.disabled = false;
      }
    });

    controls.append(textarea, runBtn);
    body.append(controls, statusLine, outWrap);
  }

  function renderLibrary() {
    titleEl.textContent = "本地文献收藏夹与最近检索记录";
    body.replaceChildren();
    const grid = node("div", undefined, "wb-two-col");

    const basketCol = node("section", undefined, "wb-col");
    const basketMap = getBasket();
    const items = Object.values(basketMap).sort((a, b) => (b.added || 0) - (a.added || 0));
    const bHead = node("div", undefined, "wb-card-head");
    bHead.append(node("h3", `本地文献收藏夹 · ${fmt(items.length)} 篇`, "block-title"));
    if (items.length) {
      bHead.append(
        button("清空收藏", () => {
          clearBasket();
          refreshBadge();
          renderLibrary();
        }, "btn btn-xs btn-ghost")
      );
    }
    basketCol.append(bHead);
    if (items.length) {
      const bActs = node("div", undefined, "detail-actions");
      bActs.append(
        button("复制全部 DOI", async () => {
          const dois = items.map(x => cleanDoi(x.doi)).filter(Boolean);
          await copyText(dois.join("\n"));
          ctx.toast(`已复制 ${fmt(dois.length)} 个 DOI`);
        }, "btn btn-sm"),
        button("提交服务端持久导出", async () => {
          const oaIds = items.filter(x => x.source !== "arxiv").map(x => x.id);
          if (!oaIds.length) {
            ctx.toast("收藏夹中暂无可导出的主库文献");
            return;
          }
          await ctx.createServerExport(oaIds);
          open("exports", false);
        }, "btn btn-sm btn-primary")
      );
      basketCol.append(bActs);
      const list = node("div", undefined, "wb-list");
      for (const item of items) {
        const row = node("div", undefined, "wb-cand");
        const acts = node("div", undefined, "detail-actions");
        acts.append(
          button("图谱", () => ctx.openCitationNetwork?.(shortId(item.id)), "btn btn-xs btn-ghost"),
          button("移除", () => {
            removeFromBasket(item.id);
            refreshBadge();
            renderLibrary();
          }, "btn btn-xs btn-ghost")
        );
        row.append(
          button(`${item.title} (${item.year || "—"})`, () => ctx.loadDetail("works", shortId(item.id)), "title-button"),
          acts
        );
        list.append(row);
      }
      basketCol.append(list);
    } else {
      basketCol.append(node("p", "在检索结果、详情栏或引文图谱中点击「收藏」，即可跨多次检索积累文献清单。", "muted small"));
    }

    const histCol = node("section", undefined, "wb-col");
    const history = getSearchHistory();
    const hHead = node("div", undefined, "wb-card-head");
    hHead.append(node("h3", `最近检索记录 · ${fmt(history.length)} 条`, "block-title"));
    if (history.length) {
      hHead.append(
        button("清空历史", () => {
          clearSearchHistory();
          renderLibrary();
        }, "btn btn-xs btn-ghost")
      );
    }
    histCol.append(hHead);
    if (history.length) {
      const list = node("div", undefined, "wb-list");
      for (const h of history) {
        const row = node("div", undefined, "wb-cand");
        row.append(
          button(h.label, () => ctx.applyHistory(h.search), "title-button"),
          node("span", new Date(h.time).toLocaleString("zh-CN"), "muted xsmall")
        );
        list.append(row);
      }
      histCol.append(list);
    } else {
      histCol.append(node("p", "尚无本地检索历史。", "muted small"));
    }

    grid.append(basketCol, histCol);
    body.append(grid);
  }

  async function renderMonitor() {
    titleEl.textContent = "服务状态、索引覆盖与实时性能快照";
    body.replaceChildren();
    await renderMetricsInto(body, ctx);
  }

  return { open, close, refreshBadge, activeTab: () => currentTab };
}

async function renderMetricsInto(container, ctx) {
  const loading = node("p", "正在读取 /status、/capabilities 与 /metrics…", "muted small");
  container.append(loading);
  try {
    const st = ctx.status() || (await ctx.request("/status")).data;
    const cap = ctx.capabilities() || (await ctx.request("/capabilities")).data;
    let met = null;
    try {
      met = (await ctx.request("/metrics", { format: "json" })).data;
    } catch {
      met = null;
    }
    container.replaceChildren();

    const drift = st.version_drift || {};
    if (Object.keys(drift).length) {
      container.append(
        node(
          "p",
          "检测到常驻服务版本漂移：" +
            Object.entries(drift)
              .map(([k, v]) => `${k} (${v.running_version} ≠ ${v.expected_version})`)
              .join("、"),
          "wb-alert"
        )
      );
    }
    if (st.resource_alerts?.active) {
      container.append(
        node(
          "p",
          `活跃资源告警：${st.resource_alerts.reason}（已保活在线库：${st.resource_alerts.engines_preserved ? "是" : "否"}）`,
          "wb-alert"
        )
      );
    }

    const kpi = node("div", undefined, "wb-kpi-grid");
    const addKpi = (label, val, note) => {
      const box = node("div", undefined, "wb-kpi");
      box.append(node("span", label, "muted xsmall"), node("strong", val), note ? node("small", note, "muted xsmall") : node("span"));
      kpi.append(box);
    };
    addKpi("服务版本", st.application_version ? "v" + st.application_version : "—", st.generation || "");
    addKpi("版本折叠 / 引文去重", st.version_groups?.search_folding ? "已就绪" : "未启用", st.version_groups?.release || "无发布版本群");
    addKpi("全库作者加速索引", st.author_works_index_ready ? "已就绪" : "未构建", "metadata 范围作者检索加速");
    const ovl = st.overlay || cap.overlay || {};
    addKpi(
      "永久增量 Overlay",
      ovl.ready ? `+${fmt(ovl.works_count || 0)} 篇` : ovl.enabled ? "等待入库" : "未启用",
      ovl.ready
        ? `馆藏标签 ${fmt(ovl.enrichment_count || 0)} · Worker ${ovl.worker_ready ? "在线" : "离线"}`
        : `Worker ${ovl.worker_ready ? "在线" : "离线"}`
    );
    addKpi("导出 Worker", cap.exports?.worker_ready ? "运行中" : "未启动", `认证：${st.auth_required === false ? "内网免密" : "API Key"}`);
    if (met) {
      addKpi("本 Worker 请求数", fmt(met.requests_total), `慢查询 ${fmt(met.slow_requests_total)} · 过载拒收 ${fmt(met.overload_rejected_total)}`);
      const dCache = met.hot_cache?.details || {};
      addKpi(
        "详情热点缓存",
        `${Math.round((dCache.hit_rate || 0) * 100)}%`,
        `命中 ${fmt(dCache.hits || 0)} / 条目 ${fmt(dCache.entries || 0)}`
      );
    }
    container.append(kpi);

    const cov = st.search_coverage?.entities || {};
    const indexed = Object.entries(cov).filter(([, v]) => v?.ready);
    if (indexed.length) {
      const sec = node("div", undefined, "wb-chips");
      sec.append(node("span", "已上线名称检索索引：", "muted small"));
      for (const [e, v] of indexed) sec.append(node("span", `${e} (${fmt(v.indexed_entities || 0)})`, "badge badge-info"));
      container.append(sec);
    }
  } catch (err) {
    loading.textContent = "无法加载服务指标：" + err.message;
  }
}

export async function renderFoundationView(ctx, entityLabels) {
  const container = document.getElementById("foundation-body");
  if (!container) return;
  const st = ctx.status();
  if (!st) return;

  container.replaceChildren();
  const coverage = st.coverage || {};
  const searchCov = st.search_coverage || {};
  const ovl = st.overlay || {};

  const totalWorks = Number(coverage.works?.unique_entities || 0);
  const indexedWorks = Number(searchCov.entities?.works?.indexed_entities || 0);
  const ovlWorks = Number(ovl.works_count || 0);
  const enrCount = Number(ovl.enrichment_count || 0);

  // Top 2-column Bento: Donut composition + LitHub Overlay Sync Watermarks
  const topGrid = node("div", undefined, "grid-2");

  const compCard = node("div", undefined, "card");
  const compHead = node("div", undefined, "card-header");
  compHead.append(
    node("div", undefined, "").appendChild(node("h3", "快照底座、全文索引与增量分层结构", "card-title")).parentNode,
    node("span", st.generation || "local", "badge badge-ok")
  );
  compCard.append(compHead);

  const unindexedBase = Math.max(0, totalWorks - indexedWorks);
  compCard.append(
    renderDonutWidget({
      slices: [
        { label: "已上线全文检索索引 (Manticore)", value: indexedWorks, cls: "donut-c1" },
        { label: "仅元数据/引文可查底库 (DOI/ID/引文)", value: unindexedBase, cls: "donut-c2" },
        { label: "持续增量 Overlay 文献", value: Math.max(ovlWorks, 0), cls: "donut-c4" },
      ],
      centerValue: totalWorks >= 1e8 ? `${(totalWorks / 1e8).toFixed(2)}亿` : fmt(totalWorks),
      centerLabel: "总文献基座",
    })
  );
  topGrid.append(compCard);

  // Overlay Watermarks Card
  const ovlCard = node("div", undefined, "card");
  const ovlHead = node("div", undefined, "card-header");
  const ovlTitleWrap = node("div");
  ovlTitleWrap.append(
    node("h3", "持续增量层 (oa_overlay) 同步水位线", "card-title"),
    node(
      "div",
      `OVL→W 自动晋升别名 ${fmt(ovl.alias_count || 0)} 条 · 覆盖底库旧记录 ${fmt(ovl.suppressed_base_count || 0)} 条 · 待处理队列 ${fmt(
        ovl.pending_jobs || 0
      )}`,
      "card-subtitle"
    )
  );
  ovlHead.append(
    ovlTitleWrap,
    node("span", ovl.ready ? "Overlay 在线" : ovl.enabled ? "已启用待写入" : "未启用", ovl.ready ? "badge badge-violet" : "badge badge-neutral")
  );
  ovlCard.append(ovlHead);

  const wmEntries = Object.entries(ovl.watermarks_by_source || {});
  if (wmEntries.length) {
    const wrap = node("div", undefined, "table-wrap");
    const tbl = node("table", undefined, "data-table");
    const thead = node("thead");
    const hr = node("tr");
    for (const h of ["增量数据源", "当前同步水位线", "更新时间"]) hr.append(node("th", h));
    thead.append(hr);
    const tbody = node("tbody");
    for (const [srcKey, val] of wmEntries) {
      const tr = node("tr");
      const friendly = SOURCE_LABELS[srcKey] || srcKey;
      tr.append(node("td", friendly));
      let wmStr = "—";
      if (typeof val === "object" && val !== null) {
        const parts = [];
        if (val.latest_record_date) parts.push(String(val.latest_record_date));
        if (val.record_count != null) parts.push(`${fmt(val.record_count)} 条`);
        if (parts.length) {
          wmStr = parts.join(" · ");
        } else {
          wmStr = String(val.watermark || val.latest_batch_id || val.batch_id || "—");
        }
      } else if (val != null) {
        wmStr = String(val);
      }
      const updStr = typeof val === "object" && val !== null ? (val.updated_at || "—").slice(0, 19).replace("T", " ") : (ovl.updated_at || "—").slice(0, 19).replace("T", " ");
      const wmTd = node("td", wmStr, "mono small");
      if (typeof val === "object" && val !== null && val.latest_batch_id) {
        wmTd.title = `最新批次：${val.latest_batch_id}`;
      }
      tr.append(wmTd, node("td", updStr, "mono xsmall muted"));
      tbody.append(tr);
    }
    tbl.append(thead, tbody);
    wrap.append(tbl);
    ovlCard.append(wrap);
  } else {
    ovlCard.append(
      node(
        "p",
        ovl.ready
          ? `当前已挂载 +${fmt(ovlWorks)} 篇增量文献与 ${fmt(enrCount)} 条扩展侧表标签；暂无按源细分水位线回执。`
          : "当前实例以纯冻结快照模式运行；配置 overlay.enabled 并接收上游增量批次后将在此实时展示各源同步水位线。",
        "muted small"
      )
    );
  }
  const lhPortal = ctx.publicLithubUrl?.();
  if (lhPortal) {
    const lhLabel = ctx.publicLithubLabel?.() || "关联文献馆藏";
    const jumpRow = node("div", undefined, "detail-actions");
    jumpRow.append(safeLink(lhPortal, `打开${lhLabel}大盘 ↗`, "btn btn-sm btn-accent"));
    ovlCard.append(jumpRow);
  }
  topGrid.append(ovlCard);
  container.append(topGrid);

  // Runtime Metrics Card
  const metCard = node("div", undefined, "card");
  const metHead = node("div", undefined, "card-header");
  metHead.append(node("h3", "API 服务运行时指标与热点缓存", "card-title"));
  metCard.append(metHead);
  const metBody = node("div");
  metCard.append(metBody);
  container.append(metCard);
  await renderMetricsInto(metBody, ctx);

  // 21-Entity Coverage Matrix Table
  const entEntries = Object.entries(coverage);
  if (entEntries.length) {
    const entCard = node("div", undefined, "card");
    const entHead = node("div", undefined, "card-header");
    entHead.append(
      node("h3", `本地快照 21 类实体覆盖与索引状态 (${fmt(entEntries.length)} 类)`, "card-title"),
      node("span", st.snapshot_date || st.generation || "", "mono small muted")
    );
    entCard.append(entHead);
    const wrap = node("div", undefined, "table-wrap");
    const tbl = node("table", undefined, "data-table");
    const thead = node("thead");
    const hr = node("tr");
    for (const h of ["实体类型", "导入唯一记录数", "名称检索状态", "已索引规模", "覆盖占比", "操作"]) hr.append(node("th", h));
    thead.append(hr);
    const tbody = node("tbody");
    for (const [ent, info] of entEntries) {
      const tr = node("tr");
      const totalE = Number(info?.unique_entities || 0);
      const sInfo = searchCov.entities?.[ent];
      const isDir = ctx.hasDirectory?.(ent);
      const idxCnt = isDir ? totalE : Number(sInfo?.indexed_entities || 0);
      const ready = Boolean(isDir || sInfo?.ready);
      const ratio = totalE > 0 ? Math.min(1, idxCnt / totalE) : 0;

      tr.append(
        node("td", `${entityLabels[ent] || ent} (${ent})`),
        node("td", fmt(totalE), "mono"),
        node("td", undefined).appendChild(
          node("span", isDir ? "内置字典目录" : ready ? "Manticore 索引" : "仅 ID 精确定位", ready ? "badge badge-ok" : "badge badge-neutral")
        ).parentNode,
        node("td", ready ? fmt(idxCnt) : "—", "mono")
      );
      const barTd = node("td");
      barTd.append(renderProgressBar({ ratio: ready ? ratio : 0, tone: isDir ? "info" : "ok", width: 120, height: 7 }));
      tr.append(barTd);

      const actTd = node("td");
      actTd.append(
        button("去检索", () => ctx.jumpToEntitySearch?.(ent), "btn btn-xs btn-ghost")
      );
      tr.append(actTd);
      tbody.append(tr);
    }
    tbl.append(thead, tbody);
    wrap.append(tbl);
    entCard.append(wrap);
    container.append(entCard);
  }
}
