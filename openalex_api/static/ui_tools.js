/**
 * Research Workbench modules (Batch Lookup, Reference Matcher, History & Basket, System Metrics).
 */
import { button, cleanDoi, copyText, fmt, formatBibtex, node, shortId } from "./ui_format.js";
import {
  addManyToBasket,
  clearBasket,
  clearSearchHistory,
  getBasket,
  getSearchHistory,
  removeFromBasket,
} from "./ui_state.js";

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

export function initWorkbench(ctx) {
  const panel = document.getElementById("workbench-panel");
  const body = document.getElementById("workbench-body");
  const titleEl = document.getElementById("workbench-title");
  if (!panel || !body) return { open: () => {}, close: () => {}, refreshBadge: () => {} };

  let activeTab = null;

  function close() {
    panel.hidden = true;
    activeTab = null;
    document.querySelectorAll("[data-workbench-tab]").forEach(b => b.setAttribute("aria-pressed", "false"));
  }

  document.getElementById("workbench-close")?.addEventListener("click", close);

  function refreshBadge() {
    const count = Object.keys(getBasket()).length;
    const badge = document.getElementById("basket-badge");
    if (badge) badge.textContent = count ? String(count) : "";
  }

  function open(tab) {
    if (!panel.hidden && activeTab === tab) {
      close();
      return;
    }
    activeTab = tab;
    panel.hidden = false;
    document.querySelectorAll("[data-workbench-tab]").forEach(b =>
      b.setAttribute("aria-pressed", String(b.dataset.workbenchTab === tab))
    );
    if (tab === "batch") renderBatch();
    else if (tab === "match") renderMatcher();
    else if (tab === "library") renderLibrary();
    else if (tab === "monitor") renderMonitor();
  }

  function renderBatch() {
    titleEl.textContent = "批量标识查询（DOI / Work ID / Author ID / ORCID）";
    body.replaceChildren();
    const controls = node("div", undefined, "wb-controls");
    const kindSel = node("select");
    kindSel.id = "wb-batch-kind";
    for (const [val, lbl] of [
      ["works", "文献批量查询（POST /v1/works/batch：DOI / W…）"],
      ["authors", "学者批量查询（POST /v1/authors/batch：A… / ORCID）"],
    ]) {
      const opt = node("option", lbl);
      opt.value = val;
      kindSel.append(opt);
    }
    const textarea = node("textarea", undefined, "wb-textarea");
    textarea.placeholder = "每行粘贴一个 DOI、OpenAlex ID 或 ORCID（自动按每批 100 条分片查询）\n例如：\n10.5194/gmd-9-3461-2016\nW2337225114";
    textarea.rows = 5;
    const runBtn = button("开始批量查询", null, "primary");
    const statusLine = node("p", "支持一次粘贴数百条标识，结果可直接复制 DOI/BibTeX、导出 CSV 或转入服务端持久导出。", "subtle");
    const actionsBar = node("div", undefined, "detail-actions");
    const tableWrap = node("div", undefined, "wb-table-wrap");

    runBtn.addEventListener("click", async () => {
      const items = [...new Set(textarea.value.split(/[\r\n]+/).map(s => s.trim()).filter(Boolean))];
      if (!items.length) {
        statusLine.textContent = "请至少输入一条 DOI、OpenAlex ID 或 ORCID。";
        return;
      }
      const kind = kindSel.value;
      const endpoint = kind === "works" ? "/v1/works/batch" : "/v1/authors/batch";
      const select =
        kind === "works"
          ? "id,doi,title,publication_year,type,authorships,primary_location,open_access,cited_by_count,biblio" +
            (ctx.status()?.version_groups?.group_metrics_ready ? ",citation_counts_summary,doi_conflict,preprint_warning" : "")
          : "id,display_name,orcid,works_count,cited_by_count,last_known_institutions";
      runBtn.disabled = true;
      actionsBar.replaceChildren();
      tableWrap.replaceChildren();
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
              }),
              button("复制全部 BibTeX", async () => {
                await copyText(foundRecs.map(formatBibtex).join("\n\n"));
                ctx.toast(`已复制 ${fmt(foundRecs.length)} 条 BibTeX`);
              }),
              button("下载本地 CSV", () => {
                const header = ["id", "doi", "title", "publication_year", "type", "cited_by_count", "source"];
                const lines = [
                  header.join(","),
                  ...foundRecs.map(r =>
                    [
                      r.id,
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
              }),
              button("加入收藏夹", () => {
                const added = addManyToBasket(foundRecs);
                refreshBadge();
                ctx.toast(`已将 ${fmt(added)} 篇新文献加入收藏夹`);
              }),
              button("提交服务端持久导出", async () => {
                await ctx.createServerExport(foundRecs.map(r => r.id));
              })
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
              })
            );
          }
        }

        const table = node("table", undefined, "wb-table");
        const thead = node("thead");
        const hr = node("tr");
        for (const h of ["输入", "状态", "命中结果", "操作"]) hr.append(node("th", h));
        thead.append(hr);
        const tbody = node("tbody");
        const stLabels = { found: "命中", ambiguous: "歧义", not_found: "未找到" };
        for (const item of rows) {
          const tr = node("tr");
          tr.append(node("td", item.input, "mono-cell"));
          const badgeCls = item.status === "found" ? "tag oa" : item.status === "ambiguous" ? "tag warn" : "tag";
          const stTd = node("td");
          stTd.append(node("span", stLabels[item.status] || item.status, badgeCls));
          tr.append(stTd);
          const infoTd = node("td");
          const actTd = node("td");
          if (item.results?.length) {
            const first = item.results[0];
            infoTd.textContent =
              (first.title || first.display_name || first.id) +
              (first.publication_year ? ` (${first.publication_year})` : "") +
              (item.results.length > 1 ? ` · 共 ${item.results.length} 个候选` : "");
            actTd.append(
              button("查看", () => {
                ctx.loadDetail(kind, shortId(first.id));
              }, "quiet")
            );
          } else {
            infoTd.textContent = "—";
            actTd.textContent = "—";
          }
          tr.append(infoTd, actTd);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        tableWrap.append(table);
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
    const textarea = node("textarea", undefined, "wb-textarea");
    textarea.rows = 5;
    textarea.placeholder =
      "每行一条参考文献，支持纯标题 / DOI，或用竖线分隔：标题 | 作者 | 年份 | DOI（自动按 20 条分批）\n例如：\nFengWu: Pushing the Skillful Global Medium-Range Weather Forecast | Bi | 2023";
    const runBtn = button("开始匹配", null, "primary");
    const statusLine = node("p", "唯一精确 DOI 可直接确认；标题/作者排序分数未校准，不代表自动确认身份。", "subtle");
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
        statusLine.textContent = `已完成 ${fmt(results.length)} 条参考文献匹配（标题候选均为未校准排序，请人工核对）。`;
        results.forEach((entry, idx) => {
          const card = node("article", undefined, "wb-card");
          const head = node("div", undefined, "wb-card-head");
          head.append(
            node("strong", `#${idx + 1} ${lines[idx].slice(0, 100)}`),
            node("span", entry.status, entry.status === "matched" ? "tag oa" : entry.status === "ambiguous" ? "tag warn" : "tag")
          );
          card.append(head);
          if (entry.match) {
            const m = entry.match;
            const row = node("div", undefined, "wb-cand");
            row.append(
              button(`${m.title || m.id} (${m.publication_year || "—"})`, () => ctx.loadDetail("works", shortId(m.id)), "title-button"),
              node("span", cleanDoi(m.doi) || shortId(m.id), "subtle")
            );
            card.append(row);
          } else if (entry.candidates?.length) {
            for (const cand of entry.candidates.slice(0, 3)) {
              const w = cand.work || {};
              const row = node("div", undefined, "wb-cand");
              row.append(
                button(`${w.title || w.id} (${w.publication_year || "—"})`, () => ctx.loadDetail("works", shortId(w.id)), "title-button"),
                node("span", `未校准分 ${Number(cand.score || 0).toFixed(2)} · ${cleanDoi(w.doi) || shortId(w.id)}`, "subtle")
              );
              card.append(row);
            }
          } else {
            card.append(node("p", "未找到满足条件的候选记录。", "subtle"));
          }
          outWrap.append(card);
        });
      } catch (err) {
        statusLine.textContent = "匹配失败：" + err.message;
      } finally {
        runBtn.disabled = false;
      }
    });

    body.append(textarea, runBtn, statusLine, outWrap);
  }

  function renderLibrary() {
    titleEl.textContent = "检索历史与本地收藏夹";
    body.replaceChildren();
    const grid = node("div", undefined, "wb-two-col");

    // Left: Saved Basket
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
        }, "quiet")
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
        }),
        button("导出收藏清单（服务端任务）", async () => {
          const oaIds = items.filter(x => x.source !== "arxiv").map(x => x.id);
          if (!oaIds.length) {
            ctx.toast("收藏夹中暂无 OpenAlex 文献");
            return;
          }
          await ctx.createServerExport(oaIds);
        })
      );
      basketCol.append(bActs);
      const list = node("div", undefined, "wb-list");
      for (const item of items) {
        const row = node("div", undefined, "wb-cand");
        row.append(
          button(`${item.title} (${item.year || "—"})`, () => ctx.loadDetail("works", shortId(item.id)), "title-button"),
          button("移除", () => {
            removeFromBasket(item.id);
            refreshBadge();
            renderLibrary();
          }, "quiet")
        );
        list.append(row);
      }
      basketCol.append(list);
    } else {
      basketCol.append(node("p", "在检索结果卡片或详情页点击“收藏”，即可跨多次检索收集文献并一键批量导出。", "subtle"));
    }

    // Right: Search History
    const histCol = node("section", undefined, "wb-col");
    const history = getSearchHistory();
    const hHead = node("div", undefined, "wb-card-head");
    hHead.append(node("h3", `最近检索记录 · ${fmt(history.length)} 条`, "block-title"));
    if (history.length) {
      hHead.append(
        button("清空历史", () => {
          clearSearchHistory();
          renderLibrary();
        }, "quiet")
      );
    }
    histCol.append(hHead);
    if (history.length) {
      const list = node("div", undefined, "wb-list");
      for (const h of history) {
        const row = node("div", undefined, "wb-cand");
        row.append(
          button(h.label, () => {
            close();
            ctx.applyHistory(h.search);
          }, "title-button"),
          node("span", new Date(h.time).toLocaleString("zh-CN"), "subtle")
        );
        list.append(row);
      }
      histCol.append(list);
    } else {
      histCol.append(node("p", "尚无本地检索历史。", "subtle"));
    }

    grid.append(basketCol, histCol);
    body.append(grid);
  }

  async function renderMonitor() {
    titleEl.textContent = "服务状态、索引覆盖与实时指标";
    body.replaceChildren();
    const loading = node("p", "正在读取 /status、/capabilities 与 /metrics…", "subtle");
    body.append(loading);
    try {
      const st = ctx.status() || (await ctx.request("/status")).data;
      const cap = ctx.capabilities() || (await ctx.request("/capabilities")).data;
      let met = null;
      try {
        met = (await ctx.request("/metrics", { format: "json" })).data;
      } catch {
        met = null;
      }
      body.replaceChildren();
      const kpi = node("div", undefined, "wb-kpi-grid");
      const addKpi = (label, val, note) => {
        const box = node("div", undefined, "wb-kpi");
        box.append(node("span", label, "subtle"), node("strong", val), note ? node("small", note, "subtle") : node("span"));
        kpi.append(box);
      };
      addKpi("服务版本", st.application_version ? "v" + st.application_version : "—", st.generation || "");
      addKpi("版本折叠 / 去重", st.version_groups?.search_folding ? "已就绪" : "未启用", st.version_groups?.release || "无发布版本群");
      addKpi("全库作者索引", st.author_works_index_ready ? "已就绪" : "未构建", "search_scope=metadata 加速");
      const ovl = st.overlay || cap.overlay || {};
      addKpi(
        "永久增量 Overlay",
        ovl.ready ? `+${fmt(ovl.works_count || 0)} 篇` : ovl.enabled ? "等待入库" : "未启用",
        ovl.ready
          ? `侧表 ${fmt(ovl.enrichment_count || 0)} · Worker ${ovl.worker_ready ? "在线" : "离线"}`
          : `Worker ${ovl.worker_ready ? "在线" : "离线"}`
      );
      addKpi("导出 Worker", cap.exports?.worker_ready ? "运行中" : "未启动", `认证：${st.auth_required === false ? "免密模式" : "API Key"}`);
      if (met) {
        addKpi("本 Worker 请求数", fmt(met.requests_total), `慢查询 ${fmt(met.slow_requests_total)} · 过载拒收 ${fmt(met.overload_rejected_total)}`);
        const dCache = met.hot_cache?.details || {};
        addKpi(
          "详情热点缓存",
          `${Math.round((dCache.hit_rate || 0) * 100)}%`,
          `命中 ${fmt(dCache.hits || 0)} / 条目 ${fmt(dCache.entries || 0)}`
        );
      }
      body.append(kpi);

      const drift = st.version_drift || {};
      if (Object.keys(drift).length) {
        body.append(
          node("p", "检测到常驻服务版本漂移：" + Object.entries(drift).map(([k, v]) => `${k} (${v.running_version} ≠ ${v.expected_version})`).join("、"), "wb-alert")
        );
      }
      if (st.resource_alerts?.active) {
        body.append(node("p", `活跃资源告警：${st.resource_alerts.reason}（已保活在线库：${st.resource_alerts.engines_preserved ? "是" : "否"}）`, "wb-alert"));
      }

      const cov = st.search_coverage?.entities || {};
      const indexed = Object.entries(cov).filter(([, v]) => v?.ready);
      if (indexed.length) {
        const sec = node("div", undefined, "wb-chips");
        sec.append(node("span", "已发布名称索引：", "subtle"));
        for (const [e, v] of indexed) sec.append(node("span", `${e} (${fmt(v.indexed_entities || 0)})`, "tag dedup"));
        body.append(sec);
      }
    } catch (err) {
      loading.textContent = "无法加载服务指标：" + err.message;
    }
  }

  return { open, close, refreshBadge };
}
