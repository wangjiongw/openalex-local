/**
 * OpenAlex Local Interactive Citation Network & Temporal Lineage Workspace (ui_network.js).
 * Pure SVG + DOM API; zero external libraries, zero innerHTML, zero inline styles (strict CSP).
 */

import { svgEl } from "./ui_charts.js?v=1.0.0";
import {
  buildLithubLinks,
  button,
  cleanDoi,
  copyText,
  extractLithubBadges,
  fmt,
  node,
  safeLink,
  shortId,
} from "./ui_format.js?v=1.0.0";
import { icon } from "./ui_icons.js?v=1.0.0";
import { isInBasket, toggleBasketItem } from "./ui_state.js?v=1.0.0";

const STAGE_W = 1040;
const STAGE_H = 560;

function effectiveCitations(n) {
  if (!n) return 0;
  if (n.dedup_cited_by_groups != null) return Number(n.dedup_cited_by_groups) || 0;
  return Number(n.cited_by_count) || 0;
}

function nodeRadius(n) {
  if (n.role === "focal") return 21;
  const c = Math.max(0, effectiveCitations(n));
  return Math.max(9.5, Math.min(19.5, 9.5 + Math.log10(c + 1) * 2.6));
}

function shortAuthorLabel(n) {
  if (!n.resolved) return shortId(n.id);
  const first = n.first_author ? String(n.first_author).trim().split(/\s+/).pop() : "";
  const yr = n.publication_year ? String(n.publication_year) : "";
  if (first && yr) return `${first} (${yr})`;
  if (first) return first.slice(0, 16);
  const t = String(n.title || n.id);
  return (yr ? `${yr} · ` : "") + (t.length > 16 ? t.slice(0, 15) + "…" : t);
}

function computeTemporalLayout(nodes) {
  const pos = new Map();
  const focal = nodes.find(n => n.role === "focal") || nodes[0];
  if (!focal) return { pos, minYear: null, maxYear: null };

  pos.set(focal.id, { x: STAGE_W / 2, y: STAGE_H / 2, r: nodeRadius(focal) });

  const bidir = nodes.filter(n => n.role === "bidirectional" && n.id !== focal.id);
  bidir.forEach((n, idx) => {
    const dir = idx % 2 === 0 ? -1 : 1;
    const step = Math.floor(idx / 2) + 1;
    pos.set(n.id, {
      x: STAGE_W / 2,
      y: Math.max(66, Math.min(STAGE_H - 54, STAGE_H / 2 + dir * step * 76)),
      r: nodeRadius(n),
    });
  });

  const refs = nodes.filter(n => n.role === "reference");
  const cites = nodes.filter(n => n.role === "citation");

  function placeSide(list, xMin, xMax, fallbackEarlier = true) {
    if (!list.length) return;
    const focalYear = Number(focal.publication_year) || 2024;
    const years = list.map(n => Number(n.publication_year)).filter(y => y > 1500 && y < 2100);
    const minY = years.length ? Math.min(...years) : fallbackEarlier ? focalYear - 10 : focalYear;
    const maxY = years.length ? Math.max(...years) : fallbackEarlier ? focalYear : focalYear + 2;
    const spanY = Math.max(1, maxY - minY);

    // Order vertically so high-connectivity / high-impact nodes sit near central lanes without overlap
    const sortedForY = list
      .slice()
      .sort(
        (a, b) =>
          (b.subgraph_in_degree + b.subgraph_out_degree) - (a.subgraph_in_degree + a.subgraph_out_degree) ||
          effectiveCitations(b) - effectiveCitations(a) ||
          (Number(a.publication_year) || 0) - (Number(b.publication_year) || 0)
      );

    // Alternate around center lane: 0, -1, +1, -2, +2...
    const nCount = sortedForY.length;
    const topPad = 62;
    const botPad = 56;
    const usableH = STAGE_H - topPad - botPad;
    const laneStep = usableH / Math.max(1, nCount);

    const laneOrder = [];
    const mid = (nCount - 1) / 2;
    for (let i = 0; i < nCount; i++) laneOrder.push(i);
    laneOrder.sort((a, b) => Math.abs(a - mid) - Math.abs(b - mid));

    sortedForY.forEach((item, rankIdx) => {
      const laneIdx = laneOrder[rankIdx];
      const y = nCount === 1 ? STAGE_H / 2 : topPad + laneStep * (laneIdx + 0.5);
      const yr = Number(item.publication_year);
      let ratio = 0.5;
      if (yr > 1500 && yr < 2100) {
        ratio = years.length && maxY > minY ? (yr - minY) / spanY : 0.5;
      } else {
        ratio = fallbackEarlier ? 0.15 : 0.85;
      }
      // Gentle horizontal stagger by lane parity so same-year papers never stack on identical X
      const jitter = ((laneIdx % 3) - 1) * 16;
      const x = Math.max(xMin, Math.min(xMax, xMin + ratio * (xMax - xMin) + jitter));
      pos.set(item.id, { x, y, r: nodeRadius(item) });
    });
  }

  placeSide(refs, 168, 400, true);
  placeSide(cites, 640, 872, false);

  const allYears = nodes.map(n => Number(n.publication_year)).filter(y => y > 1500 && y < 2100);
  return {
    pos,
    minYear: allYears.length ? Math.min(...allYears) : null,
    maxYear: allYears.length ? Math.max(...allYears) : null,
  };
}

function downloadJson(obj, filename) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: "application/json;charset=utf-8" }));
  const a = node("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function initCitationNetwork(ctx) {
  const root = document.getElementById("network-root");
  if (!root) {
    return { loadWork: () => {}, refreshControls: () => {}, currentWorkId: () => "" };
  }

  const netState = {
    focalQuery: "",
    scope: "record",
    sort: "impact",
    maxNeighbors: 24,
    onlyFulltext: false,
    data: null,
    selectedNodeId: "",
    history: [],
    loading: false,
    error: "",
    viewBox: { x: 0, y: 0, w: STAGE_W, h: STAGE_H },
    reqTicket: 0,
  };

  // Build static workspace skeleton inside #network-root
  const toolbarCard = node("div", undefined, "card network-toolbar-card");
  const controlsRow = node("div", undefined, "network-controls-row");

  const seedForm = node("form", undefined, "network-seed-form");
  seedForm.autocomplete = "off";
  const seedInput = node("input", undefined, "filter-input");
  seedInput.id = "network-seed-input";
  seedInput.placeholder = "输入中心文献 DOI / W-ID / OVL:... / arXiv ID";
  seedInput.setAttribute("aria-label", "引文网络中心文献标识符");
  const seedBtn = node("button", undefined, "btn btn-primary btn-sm");
  seedBtn.type = "submit";
  seedBtn.id = "network-load-btn";
  seedBtn.append(icon("network", { size: 13.5 }), node("span", "构建脉络图"));
  seedForm.append(seedInput, seedBtn);

  const optionsBar = node("div", undefined, "network-options-bar");

  // Scope segmented switch (record vs group)
  const scopeSeg = node("div", undefined, "mode-segmented");
  scopeSeg.setAttribute("role", "group");
  scopeSeg.setAttribute("aria-label", "引文去重口径");
  const btnScopeRecord = button("单记录 (record)", () => {
    if (netState.scope === "record") return;
    netState.scope = "record";
    syncToolbarState();
    if (netState.focalQuery) fetchGraph(netState.focalQuery, false);
  }, "seg-btn active");
  const btnScopeGroup = button("合并版本群 (group)", () => {
    if (netState.scope === "group") return;
    netState.scope = "group";
    syncToolbarState();
    if (netState.focalQuery) fetchGraph(netState.focalQuery, false);
  }, "seg-btn");
  scopeSeg.append(btnScopeRecord, btnScopeGroup);

  const sortSelect = node("select", undefined, "filter-select");
  sortSelect.id = "network-sort";
  sortSelect.setAttribute("aria-label", "邻居节点排序方式");
  for (const [val, lbl] of [
    ["impact", "按被引影响力筛选"],
    ["recent", "按最新发表筛选"],
  ]) {
    const opt = node("option", lbl);
    opt.value = val;
    sortSelect.append(opt);
  }
  sortSelect.addEventListener("change", () => {
    netState.sort = sortSelect.value;
    if (netState.focalQuery) fetchGraph(netState.focalQuery, false);
  });

  const capSelect = node("select", undefined, "filter-select");
  capSelect.id = "network-cap";
  capSelect.setAttribute("aria-label", "单侧最大节点数");
  for (const [val, lbl] of [
    ["15", "每侧 Top 15"],
    ["24", "每侧 Top 24"],
    ["40", "每侧 Top 40"],
  ]) {
    const opt = node("option", lbl);
    opt.value = val;
    if (val === "24") opt.selected = true;
    capSelect.append(opt);
  }
  capSelect.addEventListener("change", () => {
    netState.maxNeighbors = Number(capSelect.value) || 24;
    if (netState.focalQuery) fetchGraph(netState.focalQuery, false);
  });

  const ftToggleLabel = node("label", undefined, "toggle-chip");
  const ftCheckbox = node("input");
  ftCheckbox.type = "checkbox";
  ftCheckbox.id = "network-only-fulltext";
  ftCheckbox.addEventListener("change", () => {
    netState.onlyFulltext = ftCheckbox.checked;
    renderStageAndInspector();
  });
  ftToggleLabel.append(ftCheckbox, node("span", "仅显示本地全文节点"));

  optionsBar.append(scopeSeg, sortSelect, capSelect, ftToggleLabel);
  controlsRow.append(seedForm, optionsBar);

  const historyRow = node("div", undefined, "active-chips");
  historyRow.id = "network-history-bar";
  toolbarCard.append(controlsRow, historyRow);

  const layoutGrid = node("div", undefined, "network-layout");
  const canvasCard = node("div", undefined, "network-canvas-card");
  const stageHead = node("div", undefined, "network-stage-head");
  const legend = node("div", undefined, "network-legend");
  const makeLeg = (cls, text) => {
    const sp = node("span", undefined, "net-leg-item");
    sp.append(node("span", undefined, `net-swatch ${cls}`), node("span", text));
    return sp;
  };
  legend.append(
    makeLeg("swatch-ref", "参考文献 (源流)"),
    makeLeg("swatch-focal", "中心文献"),
    makeLeg("swatch-cite", "施引文献 (演进)"),
    makeLeg("swatch-ft", "LitHub 全文就绪")
  );

  const zoomControls = node("div", undefined, "pane-toolbar-right");
  const btnZoomIn = button("", () => zoomBy(0.82), "btn btn-xs btn-ghost");
  btnZoomIn.title = "放大画布";
  btnZoomIn.append(icon("zoomIn", { size: 13 }));
  const btnZoomOut = button("", () => zoomBy(1.22), "btn btn-xs btn-ghost");
  btnZoomOut.title = "缩小画布";
  btnZoomOut.append(icon("zoomOut", { size: 13 }));
  const btnZoomReset = button("复位", () => resetViewport(), "btn btn-xs btn-ghost");
  const btnExportGraph = button("导出图谱 JSON", () => {
    if (!netState.data) return;
    downloadJson(netState.data, `citation-network-${netState.data.meta.focal_id}.json`);
  }, "btn btn-xs");
  zoomControls.append(btnZoomIn, btnZoomOut, btnZoomReset, btnExportGraph);

  stageHead.append(legend, zoomControls);

  const svgWrap = node("div", undefined, "network-svg-wrap");
  svgWrap.id = "network-svg-stage";
  canvasCard.append(stageHead, svgWrap);

  const inspectorCard = node("aside", undefined, "network-inspector-card");
  inspectorCard.id = "network-inspector";
  inspectorCard.setAttribute("aria-label", "引文图谱节点检视器");

  layoutGrid.append(canvasCard, inspectorCard);
  root.append(toolbarCard, layoutGrid);

  seedForm.addEventListener("submit", e => {
    e.preventDefault();
    const q = seedInput.value.trim();
    if (!q) return;
    fetchGraph(q, true);
  });

  function syncToolbarState() {
    const groupReady = !!ctx.status()?.version_groups?.ready;
    btnScopeGroup.disabled = !groupReady;
    if (!groupReady && netState.scope === "group") netState.scope = "record";
    btnScopeRecord.classList.toggle("active", netState.scope === "record");
    btnScopeGroup.classList.toggle("active", netState.scope === "group");
    btnScopeExportState();
  }

  function btnScopeExportState() {
    btnExportGraph.disabled = !netState.data;
  }

  function resetViewport() {
    netState.viewBox = { x: 0, y: 0, w: STAGE_W, h: STAGE_H };
    applyViewBox();
  }

  function zoomBy(factor) {
    const vb = netState.viewBox;
    const nw = Math.max(320, Math.min(STAGE_W * 1.8, vb.w * factor));
    const nh = Math.max(180, Math.min(STAGE_H * 1.8, vb.h * factor));
    const cx = vb.x + vb.w / 2;
    const cy = vb.y + vb.h / 2;
    netState.viewBox = { x: cx - nw / 2, y: cy - nh / 2, w: nw, h: nh };
    applyViewBox();
  }

  function applyViewBox() {
    const svg = svgWrap.querySelector("svg");
    if (!svg) return;
    const { x, y, w, h } = netState.viewBox;
    svg.setAttribute("viewBox", `${x.toFixed(1)} ${y.toFixed(1)} ${w.toFixed(1)} ${h.toFixed(1)}`);
  }

  function renderHistoryTrail() {
    historyRow.replaceChildren();
    if (netState.history.length <= 1) return;
    historyRow.append(node("span", "探索路径：", "muted xsmall"));
    netState.history.forEach((item, idx) => {
      const isCurrent = idx === netState.history.length - 1;
      const chip = button(
        `${idx + 1}. ${item.label}`,
        () => {
          if (isCurrent) return;
          netState.history = netState.history.slice(0, idx + 1);
          fetchGraph(item.id, false);
        },
        isCurrent ? "badge badge-info" : "btn btn-xs btn-ghost"
      );
      historyRow.append(chip);
    });
  }

  async function fetchGraph(workQuery, pushHistory = true) {
    const cleanQ = String(workQuery || "").trim().replace(/^https?:\/\/(?:api\.)?openalex\.org\//i, "");
    if (!cleanQ) return;
    const ticket = ++netState.reqTicket;
    netState.focalQuery = cleanQ;
    seedInput.value = cleanQ;
    netState.loading = true;
    netState.error = "";
    seedBtn.disabled = true;
    syncToolbarState();
    renderStageAndInspector();

    try {
      const encoded = cleanQ
        .split("/")
        .map(part => encodeURIComponent(part))
        .join("/");
      const { data } = await ctx.request(`/v1/works/${encoded}/citation-network`, {
        scope: netState.scope,
        max_references: String(netState.maxNeighbors),
        max_citations: String(netState.maxNeighbors),
        sort: netState.sort,
        include_overlay: "true",
        include_lithub: "true",
      });
      if (ticket !== netState.reqTicket) return;
      netState.data = data;
      const focalNode = (data.nodes || []).find(n => n.role === "focal") || data.nodes?.[0];
      netState.selectedNodeId = focalNode ? focalNode.id : "";
      seedInput.value = data.meta?.focal_id || cleanQ;
      netState.focalQuery = data.meta?.focal_id || cleanQ;
      resetViewport();
      if (pushHistory && focalNode) {
        const last = netState.history[netState.history.length - 1];
        if (!last || last.id !== focalNode.id) {
          netState.history.push({
            id: focalNode.id,
            label: shortAuthorLabel(focalNode),
          });
          if (netState.history.length > 8) netState.history.shift();
        }
      }
      ctx.onFocalChanged?.(netState.focalQuery);
    } catch (err) {
      if (ticket !== netState.reqTicket) return;
      netState.error = err.message || "无法加载引文网络";
    } finally {
      if (ticket === netState.reqTicket) {
        netState.loading = false;
        seedBtn.disabled = false;
        syncToolbarState();
        renderHistoryTrail();
        renderStageAndInspector();
      }
    }
  }

  function bindPanZoom(svg) {
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let originVB = null;

    svg.addEventListener("pointerdown", e => {
      if (e.target.closest(".net-node-g")) return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
      originVB = { ...netState.viewBox };
      svg.setPointerCapture?.(e.pointerId);
    });

    svg.addEventListener("pointermove", e => {
      if (!dragging || !originVB) return;
      const rect = svg.getBoundingClientRect();
      const scaleX = originVB.w / Math.max(1, rect.width);
      const scaleY = originVB.h / Math.max(1, rect.height);
      netState.viewBox.x = originVB.x - (e.clientX - startX) * scaleX;
      netState.viewBox.y = originVB.y - (e.clientY - startY) * scaleY;
      applyViewBox();
    });

    const stop = () => {
      dragging = false;
      originVB = null;
    };
    svg.addEventListener("pointerup", stop);
    svg.addEventListener("pointercancel", stop);

    svg.addEventListener(
      "wheel",
      e => {
        if (!e.ctrlKey && !e.metaKey) return;
        e.preventDefault();
        zoomBy(e.deltaY > 0 ? 1.12 : 0.89);
      },
      { passive: false }
    );
  }

  function renderStageAndInspector() {
    svgWrap.replaceChildren();
    inspectorCard.replaceChildren();

    if (netState.loading) {
      const box = node("div", undefined, "empty-state");
      box.append(
        node("span", "CITATION GRAPH · LOADING", "modal-eyebrow"),
        node("h3", "正在构建时间轴引文脉络子图…"),
        node("p", "正在聚合前驱参考文献、高影响力施引文献、子图内部互引边与 LitHub 馆藏全文状态。")
      );
      svgWrap.append(box);
      inspectorCard.append(node("p", "读取图谱节点中…", "muted small"));
      return;
    }

    if (netState.error) {
      const box = node("div", undefined, "empty-state");
      box.append(
        node("span", "CITATION GRAPH · ERROR", "modal-eyebrow"),
        node("h3", "无法生成引文脉络图"),
        node("p", netState.error)
      );
      svgWrap.append(box);
      inspectorCard.append(node("p", netState.error, "muted small"));
      return;
    }

    if (!netState.data || !netState.data.nodes?.length) {
      const box = node("div", undefined, "empty-state");
      box.append(
        node("span", "CITATION LINEAGE · ATLAS", "modal-eyebrow"),
        node("h3", "输入一篇种子文献，展开学术源流与后续演进"),
        node(
          "p",
          "可在上方直接输入 DOI、W-ID 或 OVL:... 标识，也可在「文献检索」详情栏点击「展开引文网络」一键带入。画布左侧为本文引用的源流文献，右侧为引用本文的后续演进文献，虚线弧表示邻居之间的共引与互引关系。"
        )
      );
      svgWrap.append(box);
      const sideEmpty = node("div", undefined, "empty-state");
      sideEmpty.append(
        node("span", "NODE INSPECTOR", "modal-eyebrow"),
        node("h3", "节点检视与多跳下钻"),
        node("p", "加载图谱后，点击任意节点即可查看摘要、共引频次、馆藏全文入口，或将其设为新中心继续下钻。")
      );
      inspectorCard.append(sideEmpty);
      return;
    }

    const allNodes = netState.data.nodes;
    const visibleNodes = netState.onlyFulltext
      ? allNodes.filter(n => n.role === "focal" || n.lithub_enrichment?.fulltext_available)
      : allNodes;
    const visibleSet = new Set(visibleNodes.map(n => n.id));
    const visibleEdges = (netState.data.edges || []).filter(
      e => visibleSet.has(e.source) && visibleSet.has(e.target)
    );

    if (!visibleSet.has(netState.selectedNodeId)) {
      netState.selectedNodeId = visibleNodes[0]?.id || "";
    }

    const { pos, minYear, maxYear } = computeTemporalLayout(visibleNodes);
    const meta = netState.data.meta || {};
    const focalNode = visibleNodes.find(n => n.role === "focal") || visibleNodes[0];

    // Build SVG canvas
    const { x, y, w, h } = netState.viewBox;
    const svg = svgEl("svg", {
      viewBox: `${x} ${y} ${w} ${h}`,
      class: "network-svg",
      role: "img",
      "aria-label": `${focalNode?.title || meta.focal_id} 的引文脉络图`,
    });

    // Zone guide lines & headers
    const guides = svgEl(
      "g",
      { class: "net-guides" },
      svgEl("line", { x1: 438, y1: 24, x2: 438, y2: STAGE_H - 26, class: "net-axis-line" }),
      svgEl("line", { x1: 602, y1: 24, x2: 602, y2: STAGE_H - 26, class: "net-axis-line" }),
      svgEl(
        "text",
        { x: 235, y: 26, "text-anchor": "middle", class: "net-band-label" },
        `← 学术源流 · 参考文献 (${fmt(meta.returned_references)} / ${fmt(meta.total_references)})`
      ),
      svgEl(
        "text",
        { x: STAGE_W / 2, y: 26, "text-anchor": "middle", class: "net-band-label" },
        focalNode?.publication_year ? `中心 (${focalNode.publication_year})` : "中心文献"
      ),
      svgEl(
        "text",
        { x: 805, y: 26, "text-anchor": "middle", class: "net-band-label" },
        `后续演进 · 施引文献 (${fmt(meta.returned_citations)} / ${fmt(meta.total_citations)}) →`
      )
    );
    if (minYear && maxYear) {
      guides.appendChild(
        svgEl(
          "text",
          { x: STAGE_W / 2, y: STAGE_H - 12, "text-anchor": "middle", class: "net-year-tick" },
          `时间跨度 ${minYear} — ${maxYear} · 内部互引边 ${fmt(meta.cross_edges_count || 0)} 条（按住空白处可拖拽，Ctrl+滚轮缩放）`
        )
      );
    }
    svg.appendChild(guides);

    // Build adjacency lookup for hover highlighting
    const neighborsOf = new Map();
    for (const n of visibleNodes) neighborsOf.set(n.id, new Set([n.id]));
    for (const e of visibleEdges) {
      neighborsOf.get(e.source)?.add(e.target);
      neighborsOf.get(e.target)?.add(e.source);
    }

    const edgesGroup = svgEl("g", { class: "net-edges-layer" });
    const edgeDomItems = [];
    for (const e of visibleEdges) {
      const p1 = pos.get(e.source);
      const p2 = pos.get(e.target);
      if (!p1 || !p2) continue;
      let d = "";
      if (e.kind === "cross_citation") {
        const mx = (p1.x + p2.x) / 2;
        const dy = p2.y - p1.y;
        const curveOffset = Math.abs(p1.x - p2.x) < 120 ? (p1.x < STAGE_W / 2 ? -42 : 42) : 0;
        const my = (p1.y + p2.y) / 2 - Math.min(48, Math.max(18, Math.abs(dy) * 0.18));
        d = `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} Q ${(mx + curveOffset).toFixed(1)} ${my.toFixed(1)} ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
      } else {
        const dx = (p2.x - p1.x) * 0.48;
        d = `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} C ${(p1.x + dx).toFixed(1)} ${p1.y.toFixed(1)}, ${(p2.x - dx).toFixed(1)} ${p2.y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
      }
      const cls =
        e.kind === "focal_reference"
          ? "net-edge net-edge-ref"
          : e.kind === "focal_citation"
          ? "net-edge net-edge-cite"
          : "net-edge net-edge-cross";
      const pathNode = svgEl("path", { d, class: cls });
      edgesGroup.appendChild(pathNode);
      edgeDomItems.push({ edge: e, el: pathNode });
    }
    svg.appendChild(edgesGroup);

    const nodesGroup = svgEl("g", { class: "net-nodes-layer" });
    const nodeDomMap = new Map();

    const setHovered = hoverId => {
      if (!hoverId) {
        svg.classList.remove("has-hover");
        for (const el of nodeDomMap.values()) el.classList.remove("is-dimmed");
        for (const item of edgeDomItems) item.el.classList.remove("is-dimmed", "is-active");
        return;
      }
      svg.classList.add("has-hover");
      const activeSet = neighborsOf.get(hoverId) || new Set([hoverId]);
      for (const [nid, el] of nodeDomMap.entries()) {
        el.classList.toggle("is-dimmed", !activeSet.has(nid));
      }
      for (const item of edgeDomItems) {
        const hit = item.edge.source === hoverId || item.edge.target === hoverId;
        item.el.classList.toggle("is-active", hit);
        item.el.classList.toggle("is-dimmed", !hit);
      }
    };

    for (const n of visibleNodes) {
      const p = pos.get(n.id);
      if (!p) continue;
      const isSelected = n.id === netState.selectedNodeId;
      const hasFt = !!n.lithub_enrichment?.fulltext_available;
      const g = svgEl("g", {
        class: `net-node-g net-role-${n.role}`,
        transform: `translate(${p.x.toFixed(1)}, ${p.y.toFixed(1)})`,
        tabindex: "0",
        role: "button",
        "aria-label": `${n.title || n.id} (${n.publication_year || "年份未知"})`,
      });
      g.dataset.nodeId = n.id;

      if (isSelected) {
        g.appendChild(svgEl("circle", { cx: 0, cy: 0, r: (p.r + 6.5).toFixed(1), class: "net-selected-halo" }));
      }
      if (hasFt) {
        g.appendChild(svgEl("circle", { cx: 0, cy: 0, r: (p.r + 3.5).toFixed(1), class: "net-fulltext-halo" }));
      }
      g.appendChild(svgEl("circle", { cx: 0, cy: 0, r: p.r.toFixed(1), class: "net-node-circle" }));

      const labelAnchor = n.role === "reference" ? "end" : n.role === "citation" ? "start" : "middle";
      const labelDx = n.role === "reference" ? -(p.r + 9) : n.role === "citation" ? p.r + 9 : 0;
      const labelDy = n.role === "focal" || n.role === "bidirectional" ? -(p.r + 22) : 3.5;

      g.appendChild(
        svgEl(
          "text",
          { x: labelDx, y: labelDy, "text-anchor": labelAnchor, class: "net-node-label" },
          shortAuthorLabel(n)
        )
      );
      const citeVal = effectiveCitations(n);
      const subTxt = n.lithub_enrichment?.elh_id
        ? n.lithub_enrichment.elh_id
        : citeVal > 0
        ? `被引 ${fmt(citeVal)}`
        : "";
      if (subTxt) {
        g.appendChild(
          svgEl(
            "text",
            {
              x: labelDx,
              y: labelDy + 12,
              "text-anchor": labelAnchor,
              class: "net-node-sub",
            },
            subTxt
          )
        );
      }

      const tipParts = [
        n.title || n.id,
        n.publication_year ? `(${n.publication_year})` : "",
        `被引: ${fmt(citeVal)}`,
        n.lithub_enrichment?.elh_id ? `馆藏: ${n.lithub_enrichment.elh_id}` : "",
      ].filter(Boolean);
      g.appendChild(svgEl("title", {}, tipParts.join(" · ")));

      g.addEventListener("mouseenter", () => setHovered(n.id));
      g.addEventListener("mouseleave", () => setHovered(null));
      g.addEventListener("click", () => {
        netState.selectedNodeId = n.id;
        renderStageAndInspector();
      });
      g.addEventListener("keydown", e => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          netState.selectedNodeId = n.id;
          renderStageAndInspector();
        }
      });

      nodeDomMap.set(n.id, g);
      nodesGroup.appendChild(g);
    }
    svg.appendChild(nodesGroup);
    bindPanZoom(svg);
    svgWrap.appendChild(svg);

    // Render Right-Hand Node Inspector + Subgraph Node Directory
    renderNodeInspector(visibleNodes);
  }

  function renderNodeInspector(visibleNodes) {
    inspectorCard.replaceChildren();
    const meta = netState.data?.meta || {};
    const sel =
      visibleNodes.find(n => n.id === netState.selectedNodeId) ||
      visibleNodes.find(n => n.role === "focal") ||
      visibleNodes[0];
    if (!sel) return;

    const roleMap = {
      focal: { text: "当前中心文献", cls: "badge badge-warn" },
      reference: { text: "前驱参考文献 (源流)", cls: "badge badge-info" },
      citation: { text: "后续施引文献 (演进)", cls: "badge badge-ok" },
      bidirectional: { text: "双向互引节点", cls: "badge badge-violet" },
    };
    const roleInfo = roleMap[sel.role] || roleMap.reference;

    const topRow = node("div", undefined, "detail-top");
    topRow.append(node("span", roleInfo.text, roleInfo.cls), node("span", sel.id, "mono xsmall muted"));
    inspectorCard.append(topRow);

    inspectorCard.append(
      node("h3", sel.resolved ? sel.title || sel.id : `快照未收录记录 (${sel.id})`, "record-title")
    );

    if (sel.resolved) {
      const subParts = [
        sel.publication_year,
        (sel.authors_preview || []).join(" · "),
        sel.venue,
      ].filter(Boolean);
      if (subParts.length) inspectorCard.append(node("p", subParts.join(" · "), "result-subline"));

      const badgesWrap = node("div", undefined, "record-meta");
      if (sel.is_oa) badgesWrap.append(node("span", "OA", "tag oa"));
      if (sel.dedup_cited_by_groups != null) {
        badgesWrap.append(node("span", `去重被引 ${fmt(sel.dedup_cited_by_groups)}`, "tag dedup"));
      } else {
        badgesWrap.append(node("span", `源被引 ${fmt(sel.cited_by_count)}`, "tag"));
      }
      const crossDeg = (sel.subgraph_in_degree || 0) + (sel.subgraph_out_degree || 0);
      if (sel.role !== "focal" && crossDeg > 1) {
        badgesWrap.append(node("span", `子图共引连通 ${crossDeg} 边`, "badge badge-warn"));
      }
      for (const b of extractLithubBadges(sel)) {
        const el = node("span", b.text, b.cls);
        if (b.title) el.title = b.title;
        badgesWrap.append(el);
      }
      inspectorCard.append(badgesWrap);

      const actions = node("div", undefined, "hero-action-bar");
      if (sel.id !== meta.focal_id) {
        const recenterBtn = button("以此篇为新中心下钻", () => fetchGraph(sel.id, true), "btn btn-primary btn-sm");
        actions.append(recenterBtn);
      }
      actions.append(
        button("查看完整详情", () => ctx.openDetailInSearch(sel.id), "btn btn-sm")
      );

      const lhLinks = buildLithubLinks(ctx.publicLithubUrl(), sel);
      if (lhLinks.readerUrl) {
        actions.append(safeLink(lhLinks.readerUrl, "去 LitHub 阅读全文 ↗", "btn btn-accent btn-sm"));
      } else if (lhLinks.paperUrl) {
        actions.append(safeLink(lhLinks.paperUrl, "LitHub 采集档案 ↗", "btn btn-sm"));
      }
      if (sel.pdf_url) {
        actions.append(safeLink(sel.pdf_url, "OA PDF ↗", "btn btn-sm"));
      }

      const favBtn = button(isInBasket(sel.full_id || sel.id) ? "已收藏" : "收藏", () => {
        const saved = toggleBasketItem({
          id: sel.full_id || sel.id,
          title: sel.title || sel.id,
          publication_year: sel.publication_year,
          doi: sel.doi,
        });
        favBtn.textContent = saved ? "已收藏" : "收藏";
        ctx.onBasketChanged?.();
        ctx.toast(saved ? "已加入本地收藏夹" : "已从收藏夹移除");
      }, "btn btn-sm btn-ghost");
      actions.append(favBtn);

      const doiClean = cleanDoi(sel.doi);
      if (doiClean) {
        actions.append(
          button("复制 DOI", async () => {
            await copyText(doiClean);
            ctx.toast("已复制 DOI：" + doiClean);
          }, "btn btn-xs btn-ghost")
        );
      }
      inspectorCard.append(actions);
    } else {
      inspectorCard.append(
        node("p", "该参考目标仅有源记录 ID，当前快照未包含其完整标题与元数据。", "muted small")
      );
    }

    // Subgraph quick-jump list (highlights co-cited bridge papers first!)
    const neighbors = visibleNodes
      .filter(n => n.role !== "focal")
      .slice()
      .sort(
        (a, b) =>
          (b.subgraph_in_degree + b.subgraph_out_degree) - (a.subgraph_in_degree + a.subgraph_out_degree) ||
          effectiveCitations(b) - effectiveCitations(a)
      );

    if (neighbors.length) {
      inspectorCard.append(
        node("h4", `当前子图关联节点 (${fmt(neighbors.length)})`, "block-title")
      );
      const list = node("div", undefined, "wb-list");
      for (const item of neighbors) {
        const row = node("div", undefined, "wb-cand");
        const prefix = item.role === "reference" ? "[参考] " : item.role === "citation" ? "[施引] " : "[互引] ";
        const titleBtn = button(
          `${prefix}${item.title || item.id} (${item.publication_year || "—"})`,
          () => {
            netState.selectedNodeId = item.id;
            renderStageAndInspector();
          },
          "title-button small"
        );
        const rightMeta = node("span", undefined, "mono xsmall muted");
        const deg = (item.subgraph_in_degree || 0) + (item.subgraph_out_degree || 0);
        rightMeta.textContent =
          (item.lithub_enrichment?.elh_id ? `${item.lithub_enrichment.elh_id} · ` : "") +
          `被引 ${fmt(effectiveCitations(item))}` +
          (deg > 1 ? ` · 共引${deg}` : "");
        row.append(titleBtn, rightMeta);
        list.append(row);
      }
      inspectorCard.append(list);
    }
  }

  return {
    loadWork: (workId, pushHistory = true) => {
      syncToolbarState();
      return fetchGraph(workId, pushHistory);
    },
    refreshControls: () => {
      syncToolbarState();
    },
    currentWorkId: () => netState.focalQuery,
  };
}
