/**
 * OpenAlex Local Web Workspace Main Controller (app.js).
 * Pure vanilla ES Module; zero external dependencies, zero innerHTML, zero inline styles (strict CSP).
 */
import {
  buildLithubLinks,
  button,
  cleanDoi,
  copyText,
  extractLithubBadges,
  extractLocations,
  fmt,
  formatApa,
  formatBibtex,
  formatEndpointHost,
  formatOverlayFreshness,
  formatRis,
  highlightFragment,
  node,
  reconstructAbstract,
  renderYearSparkline,
  safeLink,
  shortId,
} from "./ui_format.js?v=1.0.0";
import { hydrateIcons, icon } from "./ui_icons.js?v=1.0.0";
import { initCitationNetwork } from "./ui_network.js?v=1.0.0";
import {
  getTheme,
  isInBasket,
  popBreadcrumb,
  previousBreadcrumb,
  pushBreadcrumb,
  recordSearchHistory,
  setTheme,
  toggleBasketItem,
  toggleTheme,
} from "./ui_state.js?v=1.0.0";
import { initWorkbench, renderFoundationView } from "./ui_tools.js?v=1.0.0";

const $ = id => document.getElementById(id);

const labels = {
  works: "作品",
  authors: "作者",
  institutions: "机构",
  sources: "期刊与来源",
  publishers: "出版商",
  funders: "资助方",
  awards: "资助项目",
  topics: "主题",
  keywords: "关键词",
  concepts: "概念",
  domains: "学科领域",
  fields: "学科",
  subfields: "子学科",
  countries: "国家与地区",
  continents: "大洲",
  languages: "语言",
  licenses: "许可协议",
  "institution-types": "机构类型",
  "source-types": "来源类型",
  "work-types": "作品类型",
  sdgs: "可持续发展目标",
};

const VIEW_META = {
  search: { title: "文献检索与探索", pill: "快照 + 持续增量" },
  network: { title: "引文网络与学术脉络", pill: "时间轴引文图谱" },
  entities: { title: "学者与多维实体名录", pill: "21 类实体与学科树" },
  workbench: { title: "科研工作台与批量导出", pill: "批量查询 · 匹配 · 导出" },
  foundation: { title: "数据底座与持续增量状态", pill: "快照基座 · Overlay 水位" },
};

const filterChipLabels = {
  "search-scope": "范围",
  "search-field": "字段",
  year: "年份",
  sort: "排序",
  "author-query": "作者姓名",
  "author-id-filter": "作者ID",
  "institution-filter": "机构",
  "author-affiliation-filter": "所属机构",
  "domain-filter": "Domain",
  "field-filter": "Field",
  "subfield-filter": "Subfield",
  "country-filter": "国家",
  "license-filter": "许可",
  "language-filter": "语言",
  "topic-filter": "Topic",
  "primary-topic": "仅主 Topic",
  "source-filter": "期刊",
  "type-filter": "类型",
  "earth-group": "地学集合",
  "oa-only": "仅开放获取",
  "fold-versions": "折叠重复版本",
  "arxiv-category": "arXiv 分类",
  "arxiv-author": "arXiv 作者",
};

let key = sessionStorage.getItem("openalex-key") || "";
let status = null;
let capabilities = null;
let activeView = "search";
let dataMode = "merged"; // "merged" | "baseline" | "overlay_only" | "arxiv"
let publicLithubUrl = "";
let publicLithubLabel = "关联文献馆藏";
let nextResults = null;
let record = null;
let recordText = "";
let recordEntity = "works";
let edgeCursor = null;
let edgeDirection = "references";
let edgeScope = "record";
let currentVersionGroup = null;
let busy = false;
let detailRequest = 0;
let edgeRequest = 0;
let lastQuery = null;
let lastSearchTerms = "";
let lastOverlayHitIds = new Set();
let searchRevision = 0;
let taxonomyRevision = 0;
let toastTimer = null;
let cachedDomains = [];
let cachedFields = [];

const selectedWorks = new Set();
const loadedWorks = new Set();
const taxonomyControls = { domains: "domain-filter", fields: "field-filter", subfields: "subfield-filter" };
const directoryWorkControls = {
  ...taxonomyControls,
  countries: "country-filter",
  languages: "language-filter",
  licenses: "license-filter",
  "work-types": "type-filter",
};

const hasDirectory = entity => capabilities?.small_directories?.entities?.includes(entity);
const directoryValue = (entity, id) =>
  taxonomyControls[entity] ? id.replace(/^https?:\/\/openalex\.org\//i, "") : id.split("/").pop();

const stateFields = [
  "data-source",
  "arxiv-category",
  "arxiv-author",
  "entity",
  "query",
  "search-field",
  "search-scope",
  "author-query",
  "author-id-filter",
  "institution-filter",
  "author-affiliation-filter",
  "language-filter",
  "domain-filter",
  "field-filter",
  "subfield-filter",
  "country-filter",
  "license-filter",
  "year",
  "sort",
  "topic-filter",
  "primary-topic",
  "source-filter",
  "type-filter",
  "earth-group",
  "oa-only",
  "fold-versions",
];

// Initialize static icons & saved theme immediately
hydrateIcons(document);
applyThemeUI(setTheme(getTheme()));

function applyThemeUI(theme) {
  const iconSlot = $("theme-icon-slot");
  const lblSlot = $("theme-label-slot");
  if (iconSlot) iconSlot.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
  if (lblSlot) lblSlot.textContent = theme === "dark" ? "浅色" : "暗色";
}

$("btn-theme-toggle")?.addEventListener("click", () => {
  applyThemeUI(toggleTheme());
});

function message(text = "") {
  const el = $("message");
  if (el) el.textContent = text;
}

function toast(text) {
  const el = $("toast");
  if (!el || !text) return;
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 2400);
}

function compactCount(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "0";
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(1)}万`;
  return fmt(v);
}

function switchView(view, updateHash = true) {
  const target = VIEW_META[view] ? view : "search";
  activeView = target;
  for (const v of Object.keys(VIEW_META)) {
    const sec = $(`view-${v}`);
    if (sec) sec.hidden = v !== target;
  }
  document.querySelectorAll(".nav-item[data-view]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.view === target);
  });
  const meta = VIEW_META[target];
  if ($("topbar-view-title")) $("topbar-view-title").textContent = meta.title;
  if ($("topbar-stage-pill")) $("topbar-stage-pill").textContent = meta.pill;

  if (target === "network") {
    citationNetwork.refreshControls();
    if (!citationNetwork.currentWorkId() && record && (recordEntity === "works" || recordEntity === "arxiv")) {
      const candidateId = shortId(record.id);
      if (candidateId && !candidateId.startsWith("arxiv:")) {
        citationNetwork.loadWork(candidateId, true);
      }
    }
  } else if (target === "foundation") {
    renderFoundationView(
      {
        request,
        status: () => status,
        capabilities: () => capabilities,
        hasDirectory,
        publicLithubUrl: () => publicLithubUrl,
        publicLithubLabel: () => publicLithubLabel,
        jumpToEntitySearch: ent => {
          switchView("search");
          chooseEntity(ent);
          invalidateQuery();
          $("query")?.focus();
        },
      },
      labels
    );
  }

  if (updateHash) {
    if (target === "search") {
      if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    } else if (target === "network" && citationNetwork.currentWorkId()) {
      history.replaceState(null, "", `${location.pathname}${location.search}#view=network&id=${encodeURIComponent(citationNetwork.currentWorkId())}`);
    } else {
      history.replaceState(null, "", `${location.pathname}${location.search}#view=${target}`);
    }
  }
}

function openCitationNetwork(workId) {
  const clean = shortId(workId);
  if (!clean) return;
  switchView("network", false);
  citationNetwork.loadWork(clean, true);
  history.replaceState(null, "", `${location.pathname}${location.search}#view=network&id=${encodeURIComponent(clean)}`);
}

function setDataMode(mode, syncForm = true) {
  const valid = ["merged", "baseline", "overlay_only", "arxiv"].includes(mode) ? mode : "merged";
  dataMode = valid;
  document.querySelectorAll("[data-data-mode]").forEach(b => {
    b.classList.toggle("active", b.dataset.dataMode === valid);
  });
  if (syncForm && $("data-source")) {
    $("data-source").value = valid === "arxiv" ? "arxiv" : "openalex";
  }
  if (valid === "overlay_only" && $("entity") && $("entity").value !== "works") {
    $("entity").value = "works";
  }
  updateSource();
  updateFilterSummary();
}

function updateSelection() {
  const works = $("entity").value === "works";
  $("selected-count").textContent = `当前结果已勾选 ${fmt(selectedWorks.size)} 篇文献。`;
  $("export-selected").disabled = !works || !selectedWorks.size;
  $("select-page").disabled = !works || !loadedWorks.size;
  $("export-query").disabled = !works || !lastQuery || busy;
}

function isControlActive(el) {
  if (!el || el.disabled) return false;
  if (el.type === "checkbox") return el.checked;
  if (el.tagName === "SELECT") return el.selectedIndex > 0;
  return Boolean(el.value.trim());
}

function resetSingleControl(el) {
  if (!el) return;
  if (el.type === "checkbox") el.checked = false;
  else if (el.tagName === "SELECT") el.selectedIndex = 0;
  else el.value = "";
  if (el.id === "domain-filter") {
    $("field-filter").value = "";
    $("subfield-filter").value = "";
    loadTaxonomy();
  } else if (el.id === "field-filter") {
    $("subfield-filter").value = "";
    loadTaxonomy();
  }
  invalidateQuery();
  saveQuery();
}

function renderActiveChips() {
  const wrap = $("active-chips");
  if (!wrap) return;
  wrap.replaceChildren();
  if (dataMode === "baseline" || dataMode === "overlay_only") {
    const modeChip = node("span", undefined, "filter-chip");
    modeChip.append(
      node("span", dataMode === "baseline" ? "口径：仅冻结快照底库" : "口径：仅最新 Overlay 增量")
    );
    const rmMode = button("×", () => {
      setDataMode("merged");
      invalidateQuery();
      saveQuery();
    }, "chip-remove");
    rmMode.setAttribute("aria-label", "恢复默认融合检索口径");
    modeChip.append(rmMode);
    wrap.append(modeChip);
  }
  const candidates = [
    ...$("search-form").querySelectorAll(".filters input,.filters select"),
    $("oa-only"),
    $("fold-versions"),
    $("arxiv-category"),
    $("arxiv-author"),
  ];
  const seen = new Set();
  for (const el of candidates) {
    if (!el || seen.has(el.id) || !isControlActive(el)) continue;
    seen.add(el.id);
    const label = filterChipLabels[el.id] || el.id;
    let display = "";
    if (el.type === "checkbox") display = label;
    else if (el.tagName === "SELECT") display = `${label}：${el.selectedOptions[0]?.textContent || el.value}`;
    else display = `${label}：${el.value.trim()}`;
    const chip = node("span", undefined, "filter-chip");
    chip.append(node("span", display));
    const rm = button("×", () => resetSingleControl(el), "chip-remove");
    rm.setAttribute("aria-label", `移除 ${label}`);
    chip.append(rm);
    wrap.append(chip);
  }
}

function updateFilterSummary() {
  const controls = [
    ...$("search-form").querySelectorAll(".filters input,.filters select"),
    $("oa-only"),
    $("fold-versions"),
  ];
  const count = controls.filter(isControlActive).length + (dataMode === "baseline" || dataMode === "overlay_only" ? 1 : 0);
  const advanced = [
    ...$("advanced-filters").querySelectorAll("input,select"),
    $("oa-only"),
  ].filter(isControlActive).length;
  $("filter-summary").textContent = count ? `已启用 ${count} 项筛选或检索设置` : "使用默认检索设置";
  $("advanced-summary").textContent = advanced ? `已启用 ${advanced} 项条件` : "作者、机构、主题、期刊与学科分类";
  renderActiveChips();
}

function invalidateQuery() {
  searchRevision++;
  nextResults = null;
  lastQuery = null;
  $("more-results").hidden = true;
  updateFilterSummary();
  updateSelection();
}

async function request(path, params, payload) {
  const url = new URL(path, location.origin);
  if (params) url.search = new URLSearchParams(params).toString();
  const res = await fetch(url, {
    method: payload === undefined ? "GET" : "POST",
    headers: { ...(key ? { "X-API-Key": key } : {}), "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await res.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error("服务返回了无法读取的响应，请稍后重试。");
  }
  if (!res.ok && res.status !== 409) {
    if (res.status === 401) {
      const authErr = new Error("需要有效的访问密钥，请输入后继续。");
      authErr.status = 401;
      throw authErr;
    }
    if (res.status === 404) throw new Error("当前文献库中没有找到这条记录。");
    if (res.status === 429) throw new Error("请求较频繁，请稍候再试。");
    if (data.detail?.code === "search_not_ready") {
      throw new Error("文本检索尚未就绪。当前可以通过 DOI 或文献 ID 查看完整记录。");
    }
    const errMsg =
      typeof data.detail === "string"
        ? data.detail
        : typeof data.message === "string"
        ? data.message
        : "查询暂时不可用，请检查服务状态或稍后重试。";
    throw new Error(errMsg);
  }
  return { data, text, ambiguous: res.status === 409 };
}

function identifier(value, entity) {
  const v = value.trim().replace(/^https?:\/\/(?:api\.)?openalex\.org\//i, "");
  if (/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)?10\.\d{4,9}\//i.test(v)) {
    return { entity: "works", scheme: "doi", value: v };
  }
  if (/^OVL:(?:doi|arxiv):/i.test(v)) {
    return { entity: "works", scheme: "openalex", value: v };
  }
  if (/^(?:arxiv:\s*|https?:\/\/arxiv\.org\/abs\/)(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]+\/\d{7})(?:v\d+)?$/i.test(v)) {
    return { entity: "works", scheme: "arxiv", value: v.replace(/^https?:\/\/arxiv\.org\/abs\//i, "arxiv:") };
  }
  const prefix = {
    W: "works",
    A: "authors",
    I: "institutions",
    S: "sources",
    P: "publishers",
    F: "funders",
    G: "awards",
    T: "topics",
    C: "concepts",
  };
  if (/^[WAISPFGTC]\d+$/i.test(v) && prefix[v[0].toUpperCase()]) {
    return { entity: prefix[v[0].toUpperCase()], scheme: "openalex", value: v };
  }
  const family = v.split("/")[0];
  if (labels[family] && v.includes("/")) return { entity: family, scheme: "openalex", value: v };
  if (
    !hasDirectory(entity) &&
    !status?.search_ready &&
    entity !== "works" &&
    !["authors", "institutions", "sources", "publishers", "funders", "awards", "topics", "concepts"].includes(entity)
  ) {
    return { entity, scheme: "openalex", value: v };
  }
  return null;
}

function chooseEntity(entity) {
  $("entity").value = entity;
  if (entity !== "works" && dataMode === "overlay_only") {
    dataMode = "merged";
    document.querySelectorAll("[data-data-mode]").forEach(b => {
      b.classList.toggle("active", b.dataset.dataMode === "merged");
    });
  }
  if (status?.search_coverage?.entities?.[entity]?.ready === false) $("other-collections").open = true;
  $("search-scope").disabled = entity !== "works" || dataMode === "overlay_only";
  const works = entity === "works";
  const authors = entity === "authors";
  const foldingReady = !!status?.version_groups?.search_folding;
  const entityReady = status?.search_coverage?.entities?.[entity]?.ready;

  let tipText = "";
  if (hasDirectory(entity)) {
    tipText = "浏览已导入的小型实体目录；名称按字面子串匹配，不依赖文本索引。";
  } else if (entityReady === false) {
    tipText = `${labels[entity]}尚未建立独立名称索引；仍可通过 OpenAlex ID 查看完整记录。`;
  } else if (status?.search_ready) {
    tipText = works
      ? "搜索当前已上线文献范围；可切换快照融合、仅底库或仅最新 Overlay 增量。DOI 和 ID 定位覆盖全库。"
      : "在当前已上线的数据中检索名称；标识符定位覆盖全库。";
  }
  if (authors && status?.search_coverage?.catalog_scopes?.authors) {
    const counts = status.search_coverage.catalog_counts?.authors;
    tipText =
      "作者名称目录覆盖与已发布候选文献关联的学者；支持按机构名称与两位国家代码筛选。" +
      (counts ? ` 已索引 ${fmt(counts.indexed_entities)} / ${fmt(counts.selected_ids)} 个关联 ID。` : "");
  }
  if ($("search-note")) $("search-note").textContent = tipText;
  if ($("search-help-tip") && tipText) $("search-help-tip").setAttribute("data-tip", tipText);

  for (const el of [
    $("year"),
    $("author-query"),
    $("oa-only"),
    $("sort"),
    $("topic-filter"),
    $("primary-topic"),
    $("source-filter"),
    $("type-filter"),
    $("earth-group"),
    $("author-id-filter"),
    $("language-filter"),
    ...Object.values(taxonomyControls).map($),
    $("license-filter"),
  ]) {
    if (el) el.disabled = !works;
  }
  $("institution-filter").disabled = !(works || authors);
  $("country-filter").disabled = !(works || authors);
  $("author-affiliation-label").hidden = !authors;
  $("author-affiliation-filter").disabled = !authors;
  if (!authors) $("author-affiliation-filter").value = "";
  const foldBox = $("fold-versions");
  if (foldBox) {
    foldBox.disabled = !(works && foldingReady && $("data-source").value !== "arxiv" && dataMode !== "overlay_only");
    if (foldBox.disabled) foldBox.checked = false;
  }
  const groupSortOpt = $("sort")?.querySelector('option[value="group_cited_by_groups:desc"]');
  if (groupSortOpt) {
    groupSortOpt.disabled = !(works && foldingReady && $("data-source").value !== "arxiv");
    if (groupSortOpt.disabled && $("sort").value === "group_cited_by_groups:desc") $("sort").value = "";
  }
  if (!works) {
    $("author-query").value = "";
    $("year").value = "";
    $("oa-only").checked = false;
    $("sort").value = "";
  }
  for (const option of $("search-field").options) {
    option.disabled = !works && !["all", "title"].includes(option.value);
  }
  if ($("search-field").selectedOptions[0]?.disabled) $("search-field").value = "all";
  document.querySelectorAll(".collection-item").forEach(el => el.classList.toggle("active", el.dataset.entity === entity));
  updateSource();
  updateFilterSummary();
}

function applyBrandingAndPortals(st) {
  const ui = st?.ui || {};
  const emblem = ui.brand_emblem || "OA";
  const title = ui.brand_title || "OpenAlex Local";
  const sub = ui.brand_subtitle || "本地文献检索与引文工作台";
  if ($("brand-emblem")) $("brand-emblem").textContent = emblem;
  if ($("brand-title")) $("brand-title").textContent = title;
  if ($("brand-subtitle")) $("brand-subtitle").textContent = sub;
  document.title = `${title} · ${sub}`;

  publicLithubUrl = ui.public_lithub_url || "";
  publicLithubLabel = ui.public_lithub_label || "关联文献馆藏";
  const lhAnchor = $("link-lithub-ui");
  if (lhAnchor) {
    if (publicLithubUrl) {
      lhAnchor.href = publicLithubUrl;
      lhAnchor.hidden = false;
      if ($("label-lithub-ui")) $("label-lithub-ui").textContent = publicLithubLabel;
      const hostTxt = formatEndpointHost(publicLithubUrl);
      if ($("host-lithub-ui")) $("host-lithub-ui").textContent = hostTxt || "全文与文件管理中台";
    } else {
      lhAnchor.hidden = true;
    }
  }
}

async function refreshStatus() {
  const result = await request("/status");
  status = result.data;
  capabilities = (await request("/capabilities")).data;
  applyBrandingAndPortals(status);

  $("export-note").textContent = capabilities.exports?.worker_ready
    ? "导出 worker 正在后台运行。"
    : "导出 worker 未启动；提交的任务将排队保留，请在服务端启动 export-worker。";
  for (const [id, entity] of [
    ["author-id-filter", "authors"],
    ["institution-filter", "institutions"],
  ]) {
    $(id).placeholder = status.search_coverage?.entities?.[entity]?.ready
      ? "输入名称选择候选，或直接填 ID"
      : "名称索引未发布；直接填写 ID";
  }
  $("service-version").textContent = status.application_version ? "v" + status.application_version : "";
  $("snapshot-date").textContent = status.snapshot_date || "本地快照";
  $("generation").textContent = status.generation || "";

  const coverage = status.coverage || {};
  const totalWorks = coverage.works?.unique_entities || 0;
  const totalAuthors = coverage.authors?.unique_entities || 0;
  $("works-count").textContent = fmt(totalWorks);
  $("authors-count").textContent = fmt(totalAuthors);
  $("entity-count").textContent = String(Object.keys(coverage).length || 21);
  if ($("nav-works-pill")) $("nav-works-pill").textContent = compactCount(totalWorks);

  const searchCoverage = status.search_coverage || {};
  const indexedWorks = searchCoverage.entities?.works?.indexed_entities || 0;
  if ($("indexed-works-count")) $("indexed-works-count").textContent = fmt(indexedWorks);
  if ($("hero-generation-label")) {
    $("hero-generation-label").textContent = `${status.snapshot_date || "本地快照"} · ${status.generation || ""}`;
  }
  if ($("hero-scope-label")) {
    $("hero-scope-label").textContent = status.search_ready
      ? `范围：${(searchCoverage.published_scopes || []).join("、").replace("earth_sciences", "广义地球科学") || "已上线索引"}`
      : "仅元数据与引文定位";
  }

  const ovl = status.overlay || capabilities.overlay || {};
  if ($("overlay-works-count")) {
    $("overlay-works-count").textContent = ovl.ready ? `+${fmt(ovl.works_count || 0)}` : "0";
  }
  if ($("hero-enrichment-label")) {
    $("hero-enrichment-label").textContent = ovl.ready
      ? `侧表扩展标签 ${fmt(ovl.enrichment_count || 0)} 篇`
      : "增量层未启用或待写入";
  }
  if ($("nav-overlay-pill")) {
    $("nav-overlay-pill").textContent = ovl.ready ? `+${compactCount(ovl.works_count || 0)}` : "基座";
  }
  if ($("hero-versions-label")) {
    $("hero-versions-label").textContent = status.version_groups?.ready
      ? `版本群 ${status.version_groups.release || "已就绪"}`
      : `覆盖 ${Object.keys(coverage).length} 类实体`;
  }

  const ovlFresh = formatOverlayFreshness(ovl);
  const ovlPill = $("overlay-freshness-pill");
  if (ovlPill) {
    ovlPill.textContent = ovlFresh;
    ovlPill.hidden = !ovlFresh;
  }

  $("coverage-note").textContent = !status.search_ready
    ? "元数据与引文关系全库可查"
    : searchCoverage.engine === "manticore"
    ? `全文索引 ${fmt(indexedWorks)} 篇${ovl.ready && ovl.works_count ? ` · 持续增量 +${fmt(ovl.works_count)} 篇` : ""}`
    : "DOI、详情和引文覆盖完整快照";

  for (const option of $("earth-group").options) {
    option.disabled = !!option.value && !(searchCoverage.indexed_groups?.[option.value] > 0);
  }
  if ($("earth-group").selectedOptions[0]?.disabled) $("earth-group").value = "";

  const fullAvail = !status.metadata_ready
    ? "元数据服务暂时不可用"
    : `${status.metadata_complete ? "全量快照可查" : "部分快照可查"} · ${
        status.search_ready
          ? `文本检索可用 (${
              searchCoverage.global_search_complete
                ? "全库"
                : (searchCoverage.published_scopes || []).join("、").replace("earth_sciences", "广义地球科学")
            })`
          : "未发布文本索引"
      }${ovlFresh ? " · " + ovlFresh : ""}`;
  $("availability").textContent = fullAvail;
  if ($("availability-short")) {
    $("availability-short").textContent = !status.metadata_ready
      ? "服务未就绪"
      : status.search_ready
      ? ovl.ready
        ? "快照 + Overlay 在线"
        : "快照 + 检索在线"
      : "元数据在线";
  }
  if ($("availability-tip")) $("availability-tip").setAttribute("data-tip", fullAvail);
  if ($("live-dot")) {
    $("live-dot").className = !status.metadata_ready ? "brand-dot crit" : "brand-dot";
  }

  $("collections").replaceChildren();
  $("metadata-collections").replaceChildren();
  for (const [entity, label] of Object.entries(labels)) {
    const el = button(
      "",
      () => {
        switchView("search");
        chooseEntity(entity);
        invalidateQuery();
        $("query").focus();
      },
      "collection-item"
    );
    el.dataset.entity = entity;
    el.append(node("span", label), node("small", coverage[entity] ? compactCount(coverage[entity].unique_entities) : "—"));
    const ready = hasDirectory(entity) || searchCoverage.entities?.[entity]?.ready;
    el.title = ready ? "可按名称检索，或按 ID 查看详情" : "名称索引未发布；可按 ID 查看完整详情";
    $(ready || entity === "works" ? "collections" : "metadata-collections").append(el);
  }

  await loadTaxonomy();
  renderTaxonomyBrowser();
  chooseEntity($("entity").value);
  citationNetwork.refreshControls();
}

function renderTaxonomyBrowser() {
  const box = $("taxonomy-browser");
  if (!box) return;
  if (!cachedDomains.length) {
    box.replaceChildren(node("p", "当前部署未开放小型学科目录。", "muted small"));
    return;
  }
  box.replaceChildren();
  for (const dom of cachedDomains) {
    const domId = directoryValue("domains", dom.id);
    const grp = node("div", undefined, "tax-domain-group");
    const head = node("div", undefined, "tax-domain-head");
    head.append(
      node("span", dom.display_name || domId),
      button("检索该领域文献", () => navigateWorks("domains", dom.id), "btn btn-xs btn-ghost")
    );
    grp.append(head);
    const relatedFields = cachedFields.filter(f => {
      const fDom = f.domain?.id ? directoryValue("domains", f.domain.id) : "";
      return !fDom || fDom === domId;
    });
    if (relatedFields.length) {
      const chips = node("div", undefined, "tax-field-chips");
      for (const fld of relatedFields.slice(0, 12)) {
        chips.append(
          button(fld.display_name || directoryValue("fields", fld.id), () => navigateWorks("fields", fld.id), "btn btn-xs")
        );
      }
      grp.append(chips);
    }
    box.append(grp);
  }
}

async function connect(event) {
  event?.preventDefault();
  const supplied = $("api-key").value.trim();
  if (supplied) key = supplied;
  message();
  try {
    await refreshStatus();
    if (status.auth_required === false) {
      key = "";
      sessionStorage.removeItem("openalex-key");
    } else {
      sessionStorage.setItem("openalex-key", key);
    }
    $("api-key").value = "";
    $("workspace").hidden = false;
    $("connection").hidden = true;
    $("disconnect").hidden = status.auth_required === false;
    workbench.refreshBadge();
    await handleInitialDeepLink();
  } catch (error) {
    if (error?.status === 401) {
      $("workspace").hidden = true;
      $("connection").hidden = false;
      $("api-key")?.focus();
    }
    message(error.message);
  }
}

let deepLinkHandled = false;
async function handleInitialDeepLink() {
  if (deepLinkHandled) return;
  deepLinkHandled = true;

  const rawHash = (location.hash || "").replace(/^#/, "");
  const hashParams = new URLSearchParams(rawHash);
  const hashView = hashParams.get("view");
  const hashId = hashParams.get("id");
  const hashPaper = hashParams.get("paper");

  if (hashView === "network" && hashId) {
    openCitationNetwork(hashId);
    return;
  }
  if (hashPaper) {
    switchView("search", false);
    $("query").value = hashPaper;
    await search(null);
    return;
  }
  if (hashView && VIEW_META[hashView]) {
    switchView(hashView, false);
    if (hashView === "workbench") workbench.open("batch", false);
    return;
  }

  // Auto-run search/lookup when incoming deep link carries ?query=... or overlay_only browse
  const urlParams = new URLSearchParams(location.search);
  const qVal = (urlParams.get("query") || "").trim();
  if (qVal || dataMode === "overlay_only") {
    await search(null);
  }
}

function renderSkeletons(count = 3) {
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i++) {
    const sk = node("div", undefined, "skeleton-card");
    sk.append(
      node("div", undefined, "skeleton-line w-40"),
      node("div", undefined, "skeleton-line w-80"),
      node("div", undefined, "skeleton-line w-60")
    );
    frag.append(sk);
  }
  return frag;
}

function card(r, entity) {
  const article = node("article", undefined, "result-card");
  article.dataset.id = r.id;
  const sid = shortId(r.id);

  const meta = node("div", undefined, "result-meta");
  meta.append(node("span", r.publication_year || labels[entity], "result-year-pill"));
  if (r.type) meta.append(node("span", r.type, "badge badge-neutral"));
  if (r.open_access?.is_oa) meta.append(node("span", "OA", "tag oa"));
  for (const badge of extractLithubBadges(r, lastOverlayHitIds)) {
    const el = node("span", badge.text, badge.cls);
    if (badge.title) el.title = badge.title;
    meta.append(el);
  }

  const title = node("h3");
  const titleBtn = button("", () => loadDetail(entity, sid), "title-button");
  titleBtn.append(highlightFragment(r.title || r.display_name || r.id, lastSearchTerms));
  title.append(titleBtn);
  article.append(meta, title);

  if (entity === "authors" || entity === "institutions") {
    const info = [r.orcid, r.ror, r.country_code, ...(r.last_known_institutions || []).map(i => i.display_name)]
      .filter(Boolean)
      .join(" · ");
    if (info) article.append(node("p", info, "result-subline"));
  }
  if (r.source === "arxiv") {
    article.append(
      node("p", r.authors, "result-subline"),
      node("p", `arXiv · ${(r.categories || []).join(" · ")} · 首次提交 ${r.first_submitted?.slice(0, 10)}`, "result-subline")
    );
  }
  const names = (r.authorships || []).slice(0, 4).map(a => a.author?.display_name || a.raw_author_name).filter(Boolean);
  const venue = r.primary_location?.source?.display_name;
  const subParts = [
    names.length ? names.join(" · ") + ((r.authorships || []).length > 4 ? " 等" : "") : "",
    venue || "",
    cleanDoi(r.doi) || (entity === "works" ? sid : shortId(r.id)),
  ].filter(Boolean);
  if (subParts.length) article.append(node("p", subParts.join(" · "), "result-subline"));

  const tags = node("div", undefined, "result-tags");
  if (r.cited_by_count != null) tags.append(node("span", `源被引数 ${fmt(r.cited_by_count)}`, "tag"));
  if (r.citation_counts_summary?.dedup_cited_by_groups != null) {
    tags.append(node("span", `去重被引 ${fmt(r.citation_counts_summary.dedup_cited_by_groups)}`, "tag dedup"));
  }
  if (r.version_group_summary?.state === "confirmed") {
    const mCount = r.version_group_summary.members?.length;
    const gCites = r.version_group_summary.group_cited_by_groups;
    tags.append(
      node(
        "span",
        `版本群${mCount ? " " + mCount + " 版" : ""}${gCites != null ? " · 群被引 " + fmt(gCites) : ""}`,
        "tag dedup"
      )
    );
  }
  if (r.doi_conflict) tags.append(node("span", "DOI 冲突", "tag warn"));
  if (r.preprint_warning) tags.append(node("span", "疑似误标预印本", "tag warn"));
  if (tags.childNodes.length) article.append(tags);

  if (entity === "works") {
    loadedWorks.add(r.id);
    const actions = node("div", undefined, "card-actions");
    const label = node("label", undefined, "check");
    const box = node("input");
    box.type = "checkbox";
    box.checked = selectedWorks.has(r.id);
    box.addEventListener("change", () => {
      if (box.checked) selectedWorks.add(r.id);
      else selectedWorks.delete(r.id);
      updateSelection();
    });
    label.append(box, node("span", "选择"));
    actions.append(label);

    if (r.source !== "arxiv" && (/^W\d+$/.test(sid) || sid.startsWith("OVL:"))) {
      actions.append(
        button("引文图谱", () => openCitationNetwork(sid), "btn btn-xs btn-ghost")
      );
    }

    const lhLinks = buildLithubLinks(publicLithubUrl, r);
    if (lhLinks.readerUrl) {
      actions.append(safeLink(lhLinks.readerUrl, "LitHub 全文 ↗", "btn btn-xs btn-accent"));
    }

    const abstractText = r.source === "arxiv" ? r.abstract : reconstructAbstract(r.abstract_inverted_index);
    let absBox = null;
    if (abstractText) {
      const absBtn = button("摘要", () => {
        if (!absBox) {
          absBox = node("p", undefined, "card-abstract");
          absBox.append(highlightFragment(abstractText, lastSearchTerms));
          article.append(absBox);
          absBtn.textContent = "收起摘要";
        } else {
          absBox.hidden = !absBox.hidden;
          absBtn.textContent = absBox.hidden ? "摘要" : "收起摘要";
        }
      }, "btn btn-xs btn-ghost");
      actions.append(absBtn);
    }

    const doiVal = cleanDoi(r.doi);
    if (doiVal) {
      actions.append(
        button("DOI", async () => {
          await copyText(doiVal);
          toast("已复制 DOI：" + doiVal);
        }, "btn btn-xs btn-ghost")
      );
    }
    actions.append(
      button("BibTeX", async () => {
        await copyText(formatBibtex(r));
        toast("已复制 BibTeX");
      }, "btn btn-xs btn-ghost")
    );
    const favBtn = button(isInBasket(r.id) ? "已收藏" : "收藏", () => {
      const saved = toggleBasketItem(r);
      favBtn.textContent = saved ? "已收藏" : "收藏";
      workbench.refreshBadge();
      toast(saved ? "已加入本地收藏夹" : "已从收藏夹移除");
    }, "btn btn-xs btn-ghost");
    actions.append(favBtn);
    article.append(actions);
  }

  return article;
}

async function search(event, more = false) {
  event?.preventDefault();
  if (busy) return;
  if (activeView !== "search") switchView("search", false);
  busy = true;
  $("search-button").disabled = true;
  $("more-results").disabled = true;
  message();
  const revision = searchRevision;
  const t0 = performance.now();
  try {
    if ($("data-source").value === "arxiv") {
      await searchArxiv(more, revision, t0);
      return;
    }
    const value = $("query").value.trim();
    const entity = $("entity").value;
    const isOverlayOnly = entity === "works" && dataMode === "overlay_only";
    const includeOverlayParam = entity === "works" && dataMode === "baseline" ? "false" : "true";

    if (!more) {
      selectedWorks.clear();
      loadedWorks.clear();
      lastQuery = null;
      lastSearchTerms = value;
      saveQuery();
    }
    if (!more) {
      const id = !$("author-query").value.trim() ? identifier(value, entity) : null;
      if (id) {
        nextResults = null;
        $("more-results").hidden = true;
        chooseEntity(id.entity);
        await loadDetail(id.entity, id.value, id.scheme, true);
        return;
      }
      if (
        !isOverlayOnly &&
        !hasDirectory(entity) &&
        (value || $("author-query").value.trim() || $("earth-group").value) &&
        (!status?.search_ready || status?.search_coverage?.entities?.[entity]?.ready === false)
      ) {
        throw new Error("文本检索尚未就绪，请输入 DOI 或 OpenAlex ID。全部原始字段均可在详情中查看。");
      }
    }
    if (
      !more &&
      !isOverlayOnly &&
      !hasDirectory(entity) &&
      !Object.values(directoryWorkControls).some(id => $(id).value.trim()) &&
      !value &&
      !$("author-query").value.trim() &&
      !$("year").value.trim() &&
      !$("oa-only").checked &&
      !$("topic-filter").value.trim() &&
      !$("source-filter").value.trim() &&
      !$("type-filter").value &&
      !$("author-id-filter").value.trim() &&
      !$("institution-filter").value.trim() &&
      !$("author-affiliation-filter").value.trim() &&
      !$("language-filter").value.trim() &&
      !$("earth-group").value
    ) {
      throw new Error("请输入检索词、作者或筛选条件（或切换至「仅最新增量 (Overlay)」直接浏览最新入库文献）。");
    }

    const filters = [];
    if (entity === "works") {
      if ($("year").value.trim()) filters.push("year:" + $("year").value.trim());
      if ($("oa-only").checked) filters.push("is_oa:true");
    }
    if (entity === "authors") {
      const inst = $("institution-filter").value.trim().replace(/^https?:\/\/openalex\.org\//i, "");
      if (inst) {
        if (!/^I\d+$/i.test(inst)) throw new Error("请从机构候选中选择，或直接填写机构 ID（I…）。");
        filters.push("institution:" + inst.toUpperCase());
      }
      const country = $("country-filter").value.trim();
      if (country) {
        if (!/^[A-Z]{2}$/i.test(country)) throw new Error("国家请填写两位代码，例如 US。");
        filters.push("country:" + country.toUpperCase());
      }
    }
    if (entity === "works") {
      for (const [id, field, pattern] of [
        ["topic-filter", $("primary-topic").checked ? "primary_topic" : "topic", /^T\d+$/i],
        ["source-filter", "source", /^S\d+$/i],
        ["author-id-filter", "author", /^A\d+$/i],
        ["institution-filter", "institution", /^I\d+$/i],
      ]) {
        const val = $(id).value.trim().replace(/^https?:\/\/openalex\.org\//i, "");
        if (val && !pattern.test(val)) throw new Error("请从名称候选中选择，或直接填写相应的 OpenAlex ID。");
        if (val) filters.push(field + ":" + val.toUpperCase());
      }
      for (const [taxEntity, id] of Object.entries(taxonomyControls)) {
        const val = $(id).value;
        if (val) {
          if (!new RegExp("^" + taxEntity + "/\\d+$").test(val)) throw new Error("请选择有效学科 ID。");
          filters.push({ domains: "domain", fields: "field", subfields: "subfield" }[taxEntity] + ":" + val);
        }
      }
      const country = $("country-filter").value.trim();
      if (country) {
        if (!/^[A-Z]{2}$/i.test(country)) throw new Error("国家请填写两位代码，例如 US。");
        filters.push("country:" + country.toUpperCase());
      }
      const license = $("license-filter").value.trim();
      if (license) {
        if (!/^[a-z0-9-]+$/i.test(license)) throw new Error("许可请从目录选择代码。");
        filters.push("license:" + license.toLowerCase());
      }
      if ($("language-filter").value.trim()) {
        if (!/^[a-z]{2}$/i.test($("language-filter").value.trim())) throw new Error("语言请填写两位代码，例如 en。");
        filters.push("language:" + $("language-filter").value.trim().toLowerCase());
      }
      if ($("type-filter").value) filters.push("type:" + $("type-filter").value);
      if ($("earth-group").value) filters.push("earth_group:" + $("earth-group").value);
    }

    const baseSelect =
      entity === "works"
        ? "id,title,display_name,publication_year,doi,cited_by_count,type,authorships,primary_location,open_access,abstract_inverted_index,biblio"
        : "id,title,display_name,publication_year,doi,cited_by_count,type,authorships,primary_location,open_access,orcid,ror,country_code,last_known_institutions";
    let selectFields =
      entity === "works" && status?.version_groups?.group_metrics_ready
        ? baseSelect + ",version_group_summary,citation_counts_summary,doi_conflict,preprint_warning"
        : baseSelect;
    if (entity === "works" && status?.overlay?.ready && includeOverlayParam !== "false") {
      selectFields += ",lithub_enrichment";
    }
    const params = more
      ? { ...nextResults.params, cursor: nextResults.cursor }
      : {
          search: value,
          search_scope: entity === "works" ? $("search-scope").value : "available",
          search_field: $("search-field").value,
          per_page: "20",
          select: selectFields,
        };
    if (!more) {
      if (entity === "works") {
        if (includeOverlayParam === "false") params.include_overlay = "false";
        if (isOverlayOnly) params.overlay_only = "true";
      }
      if ($("author-query").value.trim()) params.author_search = $("author-query").value.trim();
      if (entity === "authors" && $("author-affiliation-filter").value.trim()) {
        params.affiliation_search = $("author-affiliation-filter").value.trim();
      }
      if (filters.length) params.filter = filters.join(",");
      if ($("sort").value) params.sort = $("sort").value;
      if (entity === "works" && $("fold-versions")?.checked && !$("fold-versions").disabled) {
        params.fold_versions = "true";
      }
    }

    const usedEntity = more ? nextResults.entity : entity;
    let route = more ? nextResults.route : `/v1/${usedEntity}`;
    const explicitMetadata = !more && usedEntity === "works" && params.search_scope === "metadata" && !isOverlayOnly;
    if (explicitMetadata && (value || $("author-query").value.trim())) {
      throw new Error("全部已导入元数据范围不支持全文关键词检索；请清空检索词或切回已上线范围。");
    }
    if ((!more && !isOverlayOnly && !status?.search_ready && !value && !$("author-query").value.trim()) || explicitMetadata) {
      route = `/${usedEntity}`;
      delete params.search;
      delete params.search_field;
      if (!explicitMetadata) delete params.search_scope;
      const aliases = {
        year: "publication_year",
        is_oa: "open_access.is_oa",
        topic: "topics.id",
        primary_topic: "primary_topic.id",
        source: "locations.source.id",
        author: "authorships.author.id",
        institution: "authorships.institutions.id",
        country: "authorships.institutions.country_code",
        language: "language",
      };
      if (params.filter) {
        params.filter = params.filter
          .split(",")
          .map(x => {
            const [field, ...rest] = x.split(":");
            return (aliases[field] || field) + ":" + rest.join(":");
          })
          .join(",");
      }
      if (params.sort) params.sort = params.sort.replace(/^year:/, "publication_year:");
    }

    if (!more) $("results").replaceChildren(renderSkeletons(3));
    const { data } = await request(route, params);
    if (revision !== searchRevision) return;
    if (usedEntity === "works" && !isOverlayOnly) {
      lastQuery = {
        route,
        params: Object.fromEntries(Object.entries(params).filter(([k]) => !["cursor", "per_page", "select"].includes(k))),
      };
    }
    if (!more) {
      $("results").replaceChildren();
      lastOverlayHitIds = new Set(data.meta?.overlay?.overlay_hit_ids || []);
    } else {
      for (const oid of data.meta?.overlay?.overlay_hit_ids || []) lastOverlayHitIds.add(oid);
    }
    for (const r of data.results) $("results").append(card(r, usedEntity));
    if (!data.results.length && !more) {
      $("results").append(
        node(
          "p",
          isOverlayOnly
            ? "当前 Overlay 增量层暂无匹配记录。"
            : data.meta.earth_complete === false
            ? "当前已上线集合没有匹配；其余地学文献仍在逐批上线。"
            : "没有匹配的记录。可以调整检索词、筛选条件或数据口径。",
          "empty"
        )
      );
    }
    const modeSuffix =
      dataMode === "overlay_only"
        ? " · 最新增量 Overlay"
        : dataMode === "baseline"
        ? " · 冻结快照基线"
        : data.meta.search_scope
        ? ` · ${
            data.meta.search_scope === "metadata"
              ? "全部已导入元数据"
              : data.meta.search_scope === "earth_sciences"
              ? "广义地球科学"
              : "全部已上线范围"
          }`
        : "";
    $("result-count").textContent = `${data.meta.count_relation === "gte" ? "≥ " : ""}${fmt(data.meta.count)} 条${modeSuffix}`;
    const elapsed = Math.max(1, Math.round(performance.now() - t0));
    if ($("query-timing")) $("query-timing").textContent = `${elapsed} ms`;
    if (!more) {
      const histLabel = [
        labels[usedEntity] || usedEntity,
        value || (isOverlayOnly ? "最新增量流" : filters.length ? filters.slice(0, 2).join(", ") : "筛选查询"),
      ].join(" · ");
      recordSearchHistory({ label: histLabel, search: location.search || "?" });
    }
    nextResults = data.meta.next_cursor
      ? {
          entity: usedEntity,
          route,
          params: Object.fromEntries(Object.entries(params).filter(([k]) => k !== "cursor")),
          cursor: data.meta.next_cursor,
        }
      : null;
    $("more-results").hidden = !nextResults;
  } catch (error) {
    if (!more && $("results").querySelector(".skeleton-card")) $("results").replaceChildren();
    message(error.message);
  } finally {
    busy = false;
    $("search-button").disabled = false;
    $("more-results").disabled = false;
    updateSelection();
  }
}

async function loadDetail(
  entity,
  value,
  scheme = "openalex",
  replaceResults = false,
  preferPublication = true,
  versionContext = null,
  fromBack = false
) {
  if (activeView !== "search") switchView("search", false);
  if (String(value).startsWith("arxiv:") && scheme !== "arxiv" && $("data-source").value === "arxiv") {
    return loadArxiv(value, replaceResults, preferPublication, fromBack);
  }
  const ticket = ++detailRequest;
  edgeRequest++;
  message();
  try {
    const lookupParams = { scheme, identifier: value };
    if (entity === "works") {
      if (dataMode === "baseline") lookupParams.include_overlay = "false";
      else if (status?.overlay?.ready) lookupParams.include_lithub = "true";
    }
    const response = await request(`/v1/${entity}/lookup`, lookupParams);
    if (ticket !== detailRequest) return;
    if (response.ambiguous) {
      $("results").replaceChildren(...response.data.candidates.map(r => card(r, entity)));
      $("result-count").textContent = "标识符对应多个记录";
      return;
    }
    record = response.data;
    recordText = response.text;
    recordEntity = entity;
    edgeCursor = null;
    edgeScope = "record";
    currentVersionGroup = null;
    if (replaceResults) {
      $("results").replaceChildren(card(record, entity));
      $("result-count").textContent = "1 条 · 精确定位";
    }
    updateSelection();

    if (!fromBack) {
      pushBreadcrumb({
        entity,
        id: shortId(record.id),
        title: record.title || record.display_name || shortId(record.id),
      });
    }
    renderDetail();

    const isCanonicalW = /^W\d+$/.test(shortId(record.id));
    if (entity === "works" && isCanonicalW && status?.version_groups?.ready) {
      try {
        const group = versionContext || (await request(`/v1/works/${record.id.split("/").pop()}/version-group`)).data;
        if (ticket !== detailRequest) return;
        versionContext = group;
        if (group.state === "confirmed") {
          currentVersionGroup = group;
          const preferred = group.preferred_openalex_id;
          if (preferPublication && preferred && record.id.split("/").pop() !== preferred) {
            await loadDetail("works", preferred, "openalex", false, false, group, true);
            return;
          }
          renderVersionGroup(group);
        }
        if (status?.version_groups?.candidate_scope) {
          await renderVersionCandidates(record.id.split("/").pop(), group.relationship_release, ticket);
        }
      } catch (error) {
        if (ticket === detailRequest) $("detail").append(node("p", "版本组暂不可用：" + error.message, "muted small"));
      }
    }
    if (entity === "works" && isCanonicalW && status?.arxiv?.ready) {
      try {
        const linked = (await request(`/v1/works/${record.id.split("/").pop()}/versions`)).data;
        if (ticket !== detailRequest) return;
        const preferences = [...new Set(linked.results.map(r => r.version_links?.preferred_openalex_id).filter(Boolean))];
        if (
          !status?.version_groups?.ready &&
          preferPublication &&
          preferences.length === 1 &&
          !record.id.endsWith("/" + preferences[0]) &&
          record.id !== preferences[0]
        ) {
          await loadDetail("works", preferences[0], "openalex", false, false, null, true);
          return;
        }
        for (const r of linked.results) {
          $("detail").prepend(button("已确认关联 · 查看 arXiv 预印本", () => loadArxiv(r.id, false, false), "btn btn-xs"));
        }
      } catch (error) {
        if (ticket === detailRequest) $("detail").append(node("p", "版本关联暂不可用：" + error.message, "muted small"));
      }
    }
    document.querySelectorAll(".result-card").forEach(el =>
      el.classList.toggle("selected", el.dataset.id.split("/").pop() === (versionContext?.requested_openalex_id || record.id.split("/").pop()))
    );
    if (innerWidth < 960) {
      $("detail").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
    }
  } catch (error) {
    if (ticket === detailRequest) message(error.message);
  }
}

function renderVersionGroup(group) {
  const box = node("section", undefined, "version-group");
  box.setAttribute("aria-label", "已确认的文献版本");
  const displayed = record.id.split("/").pop();
  box.append(
    node("h3", "已确认的文献版本群", "block-title"),
    node("p", `命中记录 ${group.requested_openalex_id} · 当前显示 ${displayed} · 关系版本 ${group.relationship_release}`, "muted small"),
    node("p", "摘要、作者、开放获取和单记录引用关系均属于当前显示记录；版本间不混用。", "muted xsmall")
  );
  if (group.assessment_mode === "automatic_rules") {
    box.append(node("p", "关联由自动规则判定，未经人工核验。", "muted xsmall"));
  }
  const controls = node("div", undefined, "version-controls");
  for (const member of group.records) {
    const label = (member.openalex_id === group.preferred_openalex_id ? "发表版" : "其他版本") + " · " + (member.record.title || member.openalex_id);
    const b = button(label, () => loadDetail("works", member.openalex_id, "openalex", false, false, group), "btn btn-xs");
    b.setAttribute("aria-pressed", String(member.openalex_id === displayed));
    controls.append(b);
  }
  controls.append(
    button("下载版本组 JSON", () => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(group, null, 2)], { type: "application/json;charset=utf-8" }));
      const a = node("a");
      a.href = url;
      a.download = group.group_id + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }, "btn btn-xs btn-ghost")
  );
  const evidence = node("details");
  const summary = node("summary", "关联证据与判定方式");
  evidence.append(summary, node("pre", JSON.stringify(group.evidence, null, 2), "raw-json"));
  box.append(controls, evidence);
  $("detail").prepend(box);
}

async function renderVersionCandidates(work, release, ticket) {
  const data = (await request(`/v1/works/${work}/version-candidates`, { relationship_release: release })).data;
  if (ticket !== detailRequest) return;
  const box = node("details", undefined, "version-group");
  box.append(
    node("summary", `待审核版本候选 · ${data.results.length}${data.next_cursor ? "+" : ""} 条`),
    node("p", `处理状态：${data.processing_state}；候选不会自动替换当前文献。`, "muted small")
  );
  for (const r of data.results) {
    const p = node("div", undefined, "detail-actions");
    p.append(
      button(r.target.title || r.target_id, () => loadDetail("works", r.target_id, "openalex", false, false), "btn btn-xs"),
      node("pre", JSON.stringify(r.evidence, null, 2), "raw-json")
    );
    box.append(p);
  }
  if (data.next_cursor) box.append(node("p", "更多候选可通过 API 的 next_cursor 分页查看。", "muted small"));
  $("detail").append(box);
}

function entityButton(entity, item) {
  return button(item.display_name || item.id, () => loadDetail(entity, item.id), "entity-link");
}

function renderDetail() {
  const root = $("detail");
  root.replaceChildren();

  const prev = previousBreadcrumb();
  if (prev) {
    const bc = node("div", undefined, "breadcrumb-bar");
    bc.append(
      button(`← 返回上一条：${prev.title.slice(0, 38)}`, () => {
        const target = popBreadcrumb();
        if (target) loadDetail(target.entity, target.id, "openalex", false, false, null, true);
      }, "btn btn-xs btn-ghost")
    );
    root.append(bc);
  }

  const top = node("div", undefined, "detail-top");
  top.append(node("span", `${recordEntity === "arxiv" ? "arXiv 预印本" : labels[recordEntity]} / FULL RECORD`, "folio"));
  const topActs = node("div", undefined, "detail-top-actions");
  if (recordEntity === "works" || recordEntity === "arxiv") {
    const fav = button(isInBasket(record.id) ? "已收藏" : "收藏", () => {
      const saved = toggleBasketItem(record);
      fav.textContent = saved ? "已收藏" : "收藏";
      workbench.refreshBadge();
      toast(saved ? "已加入本地收藏夹" : "已从收藏夹移除");
    }, "btn btn-xs btn-ghost");
    topActs.append(fav);
  }
  topActs.append(
    button("下载 JSON", () => {
      const url = URL.createObjectURL(new Blob([recordText], { type: "application/json;charset=utf-8" }));
      const a = node("a");
      a.href = url;
      a.download = (record.id?.split("/").pop() || "record") + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }, "btn btn-xs")
  );
  top.append(topActs);
  root.append(top, node("h2", record.title || record.display_name || record.id, "record-title"));

  const meta = node("div", undefined, "record-meta");
  if (record.publication_year) meta.append(node("span", record.publication_year, "result-year-pill"));
  if (record.type) meta.append(node("span", record.type, "badge badge-neutral"));
  if (record.doi) {
    meta.append(
      safeLink(record.doi.startsWith("http") ? record.doi : "https://doi.org/" + record.doi, cleanDoi(record.doi))
    );
  }
  for (const badge of extractLithubBadges(record, lastOverlayHitIds)) {
    const el = node("span", badge.text, badge.cls);
    if (badge.title) el.title = badge.title;
    meta.append(el);
  }
  root.append(meta);

  // Primary Hub Action Bar: Citation Network + LitHub Fulltext Reader
  const sid = shortId(record.id);
  if (recordEntity === "works" || recordEntity === "arxiv") {
    const heroBar = node("div", undefined, "hero-action-bar");
    if (recordEntity === "works" && (/^W\d+$/.test(sid) || sid.startsWith("OVL:"))) {
      const netBtn = button("", () => openCitationNetwork(sid), "btn btn-primary btn-sm");
      netBtn.append(icon("network", { size: 13.5 }), node("span", "展开引文网络"));
      heroBar.append(netBtn);
    }
    const lhLinks = buildLithubLinks(publicLithubUrl, record);
    if (lhLinks.readerUrl) {
      heroBar.append(safeLink(lhLinks.readerUrl, "去 LitHub 阅读全文 ↗", "btn btn-accent btn-sm"));
    } else if (lhLinks.paperUrl) {
      heroBar.append(safeLink(lhLinks.paperUrl, "查看 LitHub 采集档案 ↗", "btn btn-sm"));
    }
    if (heroBar.childNodes.length) root.append(heroBar);

    const citeBar = node("div", undefined, "cite-bar");
    citeBar.setAttribute("aria-label", "引用与标识复制");
    const doiClean = cleanDoi(record.doi);
    citeBar.append(
      button("复制 BibTeX", async () => {
        await copyText(formatBibtex(record));
        toast("已复制 BibTeX");
      }, "btn btn-xs btn-ghost"),
      button("复制 APA", async () => {
        await copyText(formatApa(record));
        toast("已复制 APA 引用");
      }, "btn btn-xs btn-ghost"),
      button("复制 RIS", async () => {
        await copyText(formatRis(record));
        toast("已复制 RIS 引用");
      }, "btn btn-xs btn-ghost")
    );
    const doiBtn = button("复制 DOI", async () => {
      await copyText(doiClean);
      toast("已复制 DOI：" + doiClean);
    }, "btn btn-xs btn-ghost");
    doiBtn.disabled = !doiClean;
    citeBar.append(
      doiBtn,
      button("复制 ID", async () => {
        await copyText(sid);
        toast("已复制 ID：" + sid);
      }, "btn btn-xs btn-ghost")
    );
    root.append(citeBar);
  }

  const tabs = node("div", undefined, "tabs");
  tabs.setAttribute("role", "tablist");
  const pane = node("div");
  pane.id = "record-pane";
  pane.setAttribute("role", "tabpanel");
  const activate = (label, render) => {
    for (const b of tabs.children) {
      b.setAttribute("aria-selected", String(b.textContent === label));
      b.tabIndex = b.textContent === label ? 0 : -1;
    }
    edgeRequest++;
    render(pane);
  };
  for (const [label, render] of [
    ["概览", overview],
    ["引用关系", relations],
    ["全部字段", raw],
  ]) {
    if (label === "引用关系" && (recordEntity !== "works" || !/^W\d+$/.test(sid))) continue;
    const b = button(label, () => activate(label, render), "");
    b.setAttribute("role", "tab");
    b.setAttribute("aria-controls", "record-pane");
    b.setAttribute("aria-selected", "false");
    tabs.append(b);
  }
  root.append(tabs, pane);
  activate("概览", overview);
  tabs.addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const buttons = [...tabs.children];
    const i = buttons.indexOf(document.activeElement);
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
        ? buttons.length - 1
        : (i + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
    buttons[next].click();
    buttons[next].focus();
  });
}

function renderLocationsCard(pane) {
  const locs = extractLocations(record);
  const oa = record.open_access;
  if (!locs.length && !oa) return;
  pane.append(node("h3", "开放获取与全文位置", "block-title"));
  if (oa) {
    pane.append(
      node(
        "p",
        oa.is_oa ? `开放获取 · ${oa.oa_status || "OA"}${oa.any_repository_has_fulltext ? " · 含仓储全文" : ""}` : "源记录未标为开放获取",
        "muted small"
      )
    );
  }
  if (locs.length) {
    const list = node("div", undefined, "locations-list");
    for (const loc of locs.slice(0, 6)) {
      const row = node("div", undefined, "location-item");
      const head = node("div", undefined, "location-info");
      head.append(node("strong", loc.label));
      if (loc.version) head.append(node("span", loc.version, "tag"));
      if (loc.license) head.append(node("span", loc.license, "tag"));
      if (loc.is_oa) head.append(node("span", "OA", "tag oa"));
      const links = node("div", undefined, "location-links");
      if (loc.pdf_url) links.append(safeLink(loc.pdf_url, "下载 PDF ↗", "link-pill pdf"));
      if (loc.landing_page_url) links.append(safeLink(loc.landing_page_url, "来源主页 ↗", "link-pill"));
      row.append(head, links);
      list.append(row);
    }
    pane.append(list);
  } else if (oa?.oa_url) {
    pane.append(safeLink(oa.oa_url, "打开源记录中的获取链接 ↗"));
  }
}

function renderCitationMetricsCard(pane) {
  if (recordEntity !== "works") return;
  const cardEl = node("section", undefined, "metrics-card");
  cardEl.append(node("h3", "引文计量与年度被引趋势", "block-title"));
  const nums = node("div", undefined, "metrics-nums");
  const addNum = (label, value) => {
    const cell = node("div", undefined, "metric-cell");
    cell.append(node("strong", value), node("span", label));
    nums.append(cell);
  };
  addNum("源被引数", record.cited_by_count != null ? fmt(record.cited_by_count) : "—");
  addNum("源参考数", Array.isArray(record.referenced_works) ? fmt(record.referenced_works.length) : "—");
  if (record.citation_counts_summary?.dedup_cited_by_groups != null) {
    addNum("去重群被引", fmt(record.citation_counts_summary.dedup_cited_by_groups));
  }
  cardEl.append(nums);

  const spark = renderYearSparkline(record.counts_by_year);
  if (spark) cardEl.append(spark);

  const sid = shortId(record.id);
  if (/^W\d+$/.test(sid)) {
    const liveResult = node("div", undefined, "live-metrics-note");
    const verifyBtn = button("核验本地实时引文计数", async () => {
      verifyBtn.disabled = true;
      liveResult.replaceChildren(node("p", "正在从本地引用索引核验…", "muted small"));
      try {
        const useGroup = currentVersionGroup?.state === "confirmed" && status?.version_groups?.group_metrics_ready;
        const { data } = await request(`/v1/works/${sid}/citation-counts`, useGroup ? { scope: "group" } : null);
        liveResult.replaceChildren();
        const parts = [
          `本地反向施引：${fmt(data.local_cited_by_count)}`,
          data.dedup_cited_by_groups != null ? `去重被引群：${fmt(data.dedup_cited_by_groups)}` : "",
          data.citing_dedup_reduction ? `去重合并：-${fmt(data.citing_dedup_reduction)}` : "",
          data.resolved_reference_targets != null ? `已解析参考目标：${fmt(data.resolved_reference_targets)}` : "",
        ].filter(Boolean);
        liveResult.append(node("p", parts.join(" · "), "muted small"));
      } catch (err) {
        liveResult.replaceChildren(node("p", "本地计数核验失败：" + err.message, "muted small"));
      } finally {
        verifyBtn.disabled = false;
      }
    }, "btn btn-xs btn-ghost");
    liveResult.append(verifyBtn);
    cardEl.append(liveResult);
  }
  pane.append(cardEl);
}

function renderAuthorWorkspace(pane) {
  if (recordEntity !== "authors") return;
  const ws = node("section", undefined, "metrics-card author-workspace");
  ws.append(node("h3", "学者概览与代表作", "block-title"));
  const nums = node("div", undefined, "metrics-nums");
  const addNum = (label, value) => {
    const cell = node("div", undefined, "metric-cell");
    cell.append(node("strong", value), node("span", label));
    nums.append(cell);
  };
  if (record.works_count != null) addNum("作品数", fmt(record.works_count));
  if (record.cited_by_count != null) addNum("源总被引", fmt(record.cited_by_count));
  if (record.summary_stats?.h_index != null) addNum("H-Index", fmt(record.summary_stats.h_index));
  if (record.orcid) nums.append(safeLink(record.orcid, "ORCID ↗", "link-pill"));
  ws.append(nums);

  const actions = node("div", undefined, "detail-actions live-metrics-note");
  actions.append(
    button("查看全库跨学科文献 (metadata)", () => navigateWorks("authors", record.id, { scope: "metadata" }), "btn btn-sm")
  );
  const topWrap = node("div", undefined, "wb-list live-metrics-note");
  const topBtn = button("加载代表作 Top 10", async () => {
    topBtn.disabled = true;
    topWrap.replaceChildren(node("p", "正在检索该学者的代表作…", "muted small"));
    try {
      const aid = shortId(record.id);
      const folding = !!status?.version_groups?.search_folding;
      const params = {
        filter: `author:${aid}`,
        per_page: "10",
        sort: folding ? "group_cited_by_groups:desc" : "cited_by_count:desc",
        select: "id,title,publication_year,cited_by_count,primary_location,doi",
      };
      if (folding) params.fold_versions = "true";
      const { data } = await request("/v1/works", params);
      topWrap.replaceChildren();
      if (!data.results?.length) {
        topWrap.append(node("p", "当前已上线文本索引中暂无该学者的文献；可点击上方查看全库元数据。", "muted small"));
      } else {
        for (const w of data.results) {
          const row = node("div", undefined, "wb-cand");
          row.append(
            button(`${w.title || w.id} (${w.publication_year || "—"})`, () => loadDetail("works", shortId(w.id)), "title-button"),
            node("span", `被引 ${fmt(w.cited_by_count)}`, "muted xsmall")
          );
          topWrap.append(row);
        }
      }
    } catch (err) {
      topWrap.replaceChildren(node("p", "加载代表作失败：" + err.message, "muted small"));
    } finally {
      topBtn.disabled = false;
    }
  }, "btn btn-sm btn-ghost");
  actions.append(topBtn);
  ws.append(actions, topWrap);
  pane.append(ws);
}

function overview(pane) {
  pane.replaceChildren();
  pane.append(node("p", record.id, "mono xsmall muted"));
  if (record.source === "arxiv") {
    pane.append(
      node("p", record.authors),
      node("p", `首次提交 ${record.first_submitted} · 最新提交 ${record.latest_submitted}`, "muted small"),
      node("p", (record.categories || []).join(" · "), "mono xsmall"),
      node("p", record.abstract, "abstract"),
      node("p", "arXiv 元数据未提供参考文献列表；已确认发表版的引用关系属于发表版。", "muted small")
    );
    renderLocationsCard(pane);
    if (record.version_links) {
      for (const v of record.version_links.confirmed) {
        pane.append(
          button(
            `${v.kind === "publication" ? "查看发表版及其参考文献" : "查看 OpenAlex 预印本"}：${v.title || v.openalex_id}`,
            () => loadDetail("works", v.openalex_id),
            "btn btn-sm"
          )
        );
      }
    }
    return;
  }

  if (record.description) pane.append(node("p", record.description, "abstract"));
  if (record.abstract_inverted_index) {
    const abs = reconstructAbstract(record.abstract_inverted_index);
    if (abs) pane.append(node("h3", "摘要", "block-title"), node("p", abs, "abstract"));
  } else if (recordEntity === "works") {
    pane.append(node("p", "源记录未提供摘要。", "muted small"));
  }

  renderCitationMetricsCard(pane);
  if (recordEntity === "works" && record.lithub_enrichment) {
    const enr = record.lithub_enrichment;
    const sec = node("section", undefined, "metrics-card author-workspace");
    sec.append(node("h3", "LitHub 馆藏语料与学科增量信息", "block-title"));
    const lines = [
      enr.elh_id ? `馆藏号：${enr.elh_id}` : "",
      enr.overlay_source ? `增量来源：${enr.overlay_source}` : "",
      enr.article_kind ? `类型：${enr.article_kind}` : "",
      enr.queue_tier ? `优先级：${enr.queue_tier}` : "",
      enr.bucket ? `年份桶：${enr.bucket}` : "",
      enr.year_release_id ? `语料包：${enr.year_release_id}` : "",
      enr.figure_count != null ? `提取图表：${fmt(enr.figure_count)} 幅` : "",
      enr.status ? `采集状态：${enr.status}` : "",
    ].filter(Boolean);
    if (lines.length) sec.append(node("p", lines.join(" · "), "muted small"));
    const badgeRow = node("div", undefined, "result-tags");
    for (const badge of extractLithubBadges(record, lastOverlayHitIds)) {
      const el = node("span", badge.text, badge.cls);
      if (badge.title) el.title = badge.title;
      badgeRow.append(el);
    }
    if (badgeRow.childNodes.length) sec.append(badgeRow);
    pane.append(sec);
  }
  renderAuthorWorkspace(pane);

  if (record.authorships?.length) {
    pane.append(node("h3", `作者与发表时机构 · ${fmt(record.authorships.length)}`, "block-title"));
    const list = node("ol", undefined, "author-list");
    for (const a of record.authorships) {
      const li = node("li");
      if (a.author?.id) li.append(entityButton("authors", a.author));
      else li.append(node("span", a.raw_author_name || "未提供姓名"));
      if (a.is_corresponding) li.append(node("span", " · 通讯作者", "muted xsmall"));
      const institutions = node("div", undefined, "institutions");
      for (const i of a.institutions || []) {
        if (institutions.childNodes.length) institutions.append(document.createTextNode(" · "));
        institutions.append(entityButton("institutions", i));
      }
      li.append(institutions);
      list.append(li);
    }
    pane.append(list);
  }

  const source = record.primary_location?.source;
  if (source?.id) {
    pane.append(node("h3", "主要出版来源", "block-title"), entityButton("sources", source));
  }

  renderLocationsCard(pane);

  for (const field of ["topics", "keywords", "concepts", "funders", "awards", "last_known_institutions"]) {
    if (!record[field]?.length) continue;
    const entity = field === "last_known_institutions" ? "institutions" : field;
    pane.append(node("h3", field === "last_known_institutions" ? "当前机构" : labels[field], "block-title"));
    const chips = node("div", undefined, "detail-actions");
    for (const item of record[field]) if (item.id) chips.append(entityButton(entity, item));
    pane.append(chips);
  }

  if (["authors", "institutions", "sources", "topics", ...Object.keys(directoryWorkControls)].includes(recordEntity)) {
    const jumpWrap = node("div", undefined, "detail-actions");
    jumpWrap.append(button("查看该实体关联的已索引文献", () => navigateWorks(recordEntity, record.id), "btn btn-sm"));
    pane.append(jumpWrap);
  }
  pane.append(node("p", `共 ${Object.keys(record).length} 个顶层字段；切换「全部字段」查看未经裁剪的完整原始 JSON。`, "muted xsmall"));
}

function raw(pane) {
  pane.replaceChildren(node("p", `${Object.keys(record).length} 个顶层字段 · 完整 API 原始响应，可下载保存。`, "muted small"));
  const pre = node("pre", recordText, "raw");
  pre.tabIndex = 0;
  pane.append(pre);
}

const relationLabels = { references: "参考文献", citations: "引用本文的文献", "related-works": "相关文献" };
function referenceCount() {
  return Array.isArray(record.referenced_works) ? record.referenced_works.length : null;
}

function relationExplanation(direction) {
  if (direction === "citations") {
    return "哪些文献引用了本文：从本地快照的参考关系反向查询，与本文是否有参考列表无关。源被引数不一定等于本地可查数量。";
  }
  if (direction === "related-works") {
    return "来自快照的 related_works 推荐列表，不代表引用关系，也不是本地语义搜索。";
  }
  const count = referenceCount();
  return `本文引用了哪些文献：${
    count === null ? "源记录未提供结构化参考文献列表" : `源记录包含 ${fmt(count)} 条参考标识`
  }。目标详情从全库元数据读取，不受文本索引范围限制。`;
}

function relations(pane) {
  pane.replaceChildren();
  edgeCursor = null;
  edgeDirection = "references";
  edgeScope = "record";

  const actions = node("div", undefined, "detail-actions relation-switch");
  actions.setAttribute("role", "group");
  actions.setAttribute("aria-label", "引用关系方向");
  for (const [value, label] of Object.entries(relationLabels)) {
    const b = button(
      value === "references" && referenceCount() !== null ? `${label} · ${fmt(referenceCount())}` : label,
      () => {
        edgeDirection = value;
        edgeCursor = null;
        loadEdges(false);
      },
      "btn btn-xs"
    );
    b.dataset.direction = value;
    b.setAttribute("aria-pressed", String(value === edgeDirection));
    actions.append(b);
  }
  actions.append(
    button("全屏时间轴图谱 ↗", () => openCitationNetwork(shortId(record.id)), "btn btn-xs btn-primary")
  );
  pane.append(actions);

  if (currentVersionGroup?.state === "confirmed" && status?.version_groups?.group_metrics_ready) {
    const scopeBar = node("div", undefined, "scope-switch");
    scopeBar.setAttribute("role", "group");
    scopeBar.setAttribute("aria-label", "引文口径");
    scopeBar.append(node("span", "引文口径：", "muted small"));
    for (const [val, lbl] of [
      ["record", "单记录 (record)"],
      ["group", "合并版本群 (group)"],
    ]) {
      const sb = button(lbl, () => {
        edgeScope = val;
        edgeCursor = null;
        loadEdges(false);
      }, "btn btn-xs btn-ghost");
      sb.dataset.edgeScope = val;
      sb.setAttribute("aria-pressed", String(val === edgeScope));
      scopeBar.append(sb);
    }
    pane.append(scopeBar);
  }
  const note = node("p", undefined, "relation-note");
  note.id = "relation-note";
  const list = node("div", undefined, "edge-list");
  list.id = "edge-list";
  list.setAttribute("aria-live", "polite");
  const more = button("加载下一页", () => loadEdges(true), "btn wide");
  more.id = "more-edges";
  more.hidden = true;
  pane.append(note, list, more);
  loadEdges(false);
}

function emptyRelations(direction) {
  const box = node("div", undefined, "relation-empty");
  if (direction === "references") {
    const count = referenceCount();
    if (count > 0) {
      box.append(
        node("h3", "参考关系与源记录不一致"),
        node("p", `源记录包含 ${fmt(count)} 条参考标识，但关系接口未返回结果。请保留本文 ID 并检查服务数据，不应视为零参考文献。`)
      );
    } else {
      box.append(
        node("h3", "快照未收录本文的参考列表"),
        node("p", "这不表示论文原文没有参考文献。有其他论文引用本文时，“引用本文的文献”仍然可以有结果。"),
        node("p", "预印本和正式发表版本是独立记录，参考列表可能不同；可用正式发表 DOI 或标题查找另一版本。系统不会自动合并版本或在线补全参考文献。")
      );
    }
    if (record.type === "preprint" && !count) {
      box.append(node("p", "当前为预印本记录：快照对预印本参考列表覆盖可能不完整；其他论文仍可引用它。", "muted small"));
    }
    if (record.referenced_works_count > 0 && !count) {
      box.append(node("p", `源声明参考数为 ${fmt(record.referenced_works_count)}，但未提供可展开的参考标识。`, "muted small"));
    }
  } else if (direction === "citations") {
    box.append(
      node("h3", "快照中未找到引用本文的文献"),
      node("p", "此结果取决于其他文献的参考列表和快照时间，不代表真实被引数为零。")
    );
  } else {
    box.append(
      node("h3", "源记录未提供相关文献"),
      node("p", "快照没有提供推荐列表，本地不会推断或生成相关记录。")
    );
  }
  return box;
}

async function loadEdges(more) {
  const ticket = ++edgeRequest;
  const direction = edgeDirection;
  const scope = edgeScope;
  const id = record.id.split("/").pop();
  const params = { select: "id,title,publication_year,doi,authorships,primary_location" };
  if (direction !== "related-works") {
    params.per_page = "20";
    if (scope === "group") params.scope = "group";
  }
  if (more && edgeCursor) params.cursor = edgeCursor;
  const target = $("edge-list");
  const moreButton = $("more-edges");
  if (!target) return;
  moreButton.disabled = true;
  message();
  document.querySelectorAll("[data-direction]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.direction === direction)));
  document.querySelectorAll("[data-edge-scope]").forEach(b => {
    b.disabled = direction === "related-works";
    b.setAttribute("aria-pressed", String(b.dataset.edgeScope === scope));
  });
  $("relation-note").textContent =
    relationExplanation(direction) +
    (direction !== "related-works" && scope === "group" ? " 当前为版本群合并去重口径（scope=group）。" : "");
  if (!more) {
    target.replaceChildren(node("p", "正在读取" + relationLabels[direction] + "…", "muted small"));
    moreButton.hidden = true;
  }
  target.setAttribute("aria-busy", "true");
  try {
    const { data } = await request(`/v1/works/${id}/${direction}`, params);
    if (ticket !== edgeRequest) return;
    if (!more) target.replaceChildren();
    for (const edge of data.results) {
      const item = node("article", undefined, "edge-item");
      const work = edge.work;
      item.append(
        edge.resolved
          ? button(work.title || "源记录未提供标题", () => loadDetail("works", edge.id), "title-button")
          : node("span", "快照中未收录的文献")
      );
      if (edge.resolved) {
        const names = (work.authorships || []).slice(0, 3).map(a => a.author?.display_name).filter(Boolean);
        item.append(node("p", [work.publication_year, names.join(" · "), work.primary_location?.source?.display_name].filter(Boolean).join(" · ")));
        const doi = node("p");
        doi.append(
          work.doi
            ? safeLink(work.doi.startsWith("http") ? work.doi : "https://doi.org/" + work.doi, "DOI: " + cleanDoi(work.doi))
            : node("span", "源记录未提供 DOI")
        );
        item.append(doi);
      } else {
        item.append(node("p", `该关联仅有源标识符 ${edge.id}，当前快照无法提供 DOI 和标题。`));
      }
      target.append(item);
    }
    if (!data.results.length && !more) target.append(emptyRelations(direction));
    edgeCursor = data.meta.next_cursor;
    moreButton.hidden = !edgeCursor;
  } catch (error) {
    if (ticket === edgeRequest) {
      if (!more) target.replaceChildren(node("p", "关系查询失败：" + error.message, "relation-empty"));
      message(error.message);
    }
  } finally {
    if (ticket === edgeRequest) {
      moreButton.disabled = false;
      target.setAttribute("aria-busy", "false");
    }
  }
}

async function loadTaxonomy() {
  const ticket = ++taxonomyRevision;
  for (const [entity, id] of Object.entries(taxonomyControls)) {
    if (!hasDirectory(entity)) continue;
    const filter =
      entity === "fields" && $("domain-filter").value
        ? "domain.id:" + $("domain-filter").value
        : entity === "subfields" && $("field-filter").value
        ? "field.id:" + $("field-filter").value
        : entity === "subfields" && $("domain-filter").value
        ? "domain.id:" + $("domain-filter").value
        : "";
    const records = [];
    let cursor = "*";
    try {
      const sel = entity === "fields" ? "id,display_name,domain" : "id,display_name";
      do {
        const { data } = await request(`/v1/${entity}`, { per_page: "100", cursor, filter, select: sel });
        records.push(...data.results);
        cursor = data.meta.next_cursor;
        if (records.length > 10000) throw new Error("学科目录超出预期规模。");
      } while (cursor);
      if (ticket !== taxonomyRevision) return;
      if (entity === "domains") cachedDomains = records;
      if (entity === "fields" && !filter) cachedFields = records;
      const select = $(id);
      const current = select.value;
      const first = select.options[0].cloneNode(true);
      select.replaceChildren(
        first,
        ...records.map(r => {
          const option = node("option", r.display_name);
          option.value = directoryValue(entity, r.id);
          return option;
        })
      );
      if ([...select.options].some(option => option.value === current)) select.value = current;
    } catch (error) {
      if (ticket === taxonomyRevision) message("学科目录加载失败：" + error.message);
      return;
    }
  }
}

function navigateWorks(entity, id, opts = {}) {
  switchView("search");
  setDataMode("merged");
  for (const name of stateFields) {
    if (["entity", "data-source", "search-field", "search-scope"].includes(name)) continue;
    const el = $(name);
    if (!el) continue;
    if (el.type === "checkbox") el.checked = false;
    else if (el.options) el.selectedIndex = 0;
    else el.value = "";
  }
  $("search-scope").value = opts.scope || "available";
  const control =
    directoryWorkControls[entity] ||
    { authors: "author-id-filter", institutions: "institution-filter", sources: "source-filter", topics: "topic-filter" }[entity];
  const value = directoryWorkControls[entity] ? directoryValue(entity, id) : id.split("/").pop();
  if ($(control).options && ![...$(control).options].some(option => option.value === value)) {
    const option = node("option", value);
    option.value = value;
    $(control).append(option);
  }
  $(control).value = value;
  chooseEntity("works");
  invalidateQuery();
  loadTaxonomy();
  search(null);
}

function bindAutocomplete() {
  const richSpecs = {
    "author-id-filter": {
      menuId: "author-suggest",
      listId: "author-options",
      entity: "authors",
      select: "id,display_name,works_count,country_code,last_known_institutions",
      subtitle: r =>
        [
          shortId(r.id),
          r.works_count != null ? `${fmt(r.works_count)} 篇` : "",
          r.country_code || "",
          (r.last_known_institutions || []).slice(0, 1).map(i => i.display_name).join(""),
        ]
          .filter(Boolean)
          .join(" · "),
    },
    "institution-filter": {
      menuId: "institution-suggest",
      listId: "institution-options",
      entity: "institutions",
      select: "id,display_name,works_count,country_code,type",
      subtitle: r =>
        [shortId(r.id), r.country_code || "", r.type || "", r.works_count != null ? `${fmt(r.works_count)} 篇` : ""]
          .filter(Boolean)
          .join(" · "),
    },
    "topic-filter": {
      menuId: "topic-suggest",
      listId: "topic-options",
      entity: "topics",
      select: "id,display_name,works_count,field",
      subtitle: r =>
        [shortId(r.id), r.field?.display_name || "", r.works_count != null ? `${fmt(r.works_count)} 篇` : ""]
          .filter(Boolean)
          .join(" · "),
    },
    "source-filter": {
      menuId: "source-suggest",
      listId: "source-options",
      entity: "sources",
      select: "id,display_name,works_count,type,is_oa",
      subtitle: r =>
        [shortId(r.id), r.type || "", r.is_oa ? "OA" : "", r.works_count != null ? `${fmt(r.works_count)} 篇` : ""]
          .filter(Boolean)
          .join(" · "),
    },
  };

  for (const [inputId, spec] of Object.entries(richSpecs)) {
    const input = $(inputId);
    const menu = $(spec.menuId);
    const datalist = $(spec.listId);
    if (!input || !menu) continue;
    let timer;
    let revision = 0;
    let activeIndex = -1;

    const closeMenu = () => {
      menu.hidden = true;
      activeIndex = -1;
    };

    const pick = val => {
      input.value = val;
      closeMenu();
      invalidateQuery();
    };

    input.addEventListener("input", () => {
      clearTimeout(timer);
      const ticket = ++revision;
      const value = input.value.trim();
      if (
        value.length < 2 ||
        /^[AIST]\d+$/i.test(value) ||
        (!hasDirectory(spec.entity) && (!status?.search_ready || status?.search_coverage?.entities?.[spec.entity]?.ready === false))
      ) {
        closeMenu();
        return;
      }
      timer = setTimeout(async () => {
        try {
          const { data } = await request(`/v1/${spec.entity}`, {
            search: value,
            search_field: "title",
            per_page: "8",
            select: spec.select,
          });
          if (ticket !== revision) return;
          if (datalist) {
            datalist.replaceChildren(
              ...data.results.map(r => {
                const option = node("option");
                option.value = directoryValue(spec.entity, r.id);
                option.label = r.display_name;
                return option;
              })
            );
          }
          menu.replaceChildren();
          activeIndex = -1;
          if (!data.results.length) {
            closeMenu();
            return;
          }
          for (const r of data.results) {
            const val = directoryValue(spec.entity, r.id);
            const item = button("", () => pick(val), "suggest-option");
            item.dataset.value = val;
            item.setAttribute("aria-selected", "false");
            item.append(node("strong", r.display_name || val), node("small", spec.subtitle(r)));
            item.addEventListener("mousedown", e => {
              e.preventDefault();
              pick(val);
            });
            menu.append(item);
          }
          menu.hidden = false;
        } catch {
          if (ticket === revision) {
            if (datalist) datalist.replaceChildren();
            closeMenu();
          }
        }
      }, 260);
    });

    input.addEventListener("keydown", e => {
      if (menu.hidden) return;
      const items = [...menu.querySelectorAll(".suggest-option")];
      if (!items.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        activeIndex = (activeIndex + 1) % items.length;
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        activeIndex = (activeIndex - 1 + items.length) % items.length;
      } else if (e.key === "Enter" && activeIndex >= 0) {
        e.preventDefault();
        pick(items[activeIndex].dataset.value);
        return;
      } else if (e.key === "Escape") {
        closeMenu();
        return;
      } else {
        return;
      }
      items.forEach((el, i) => el.setAttribute("aria-selected", String(i === activeIndex)));
    });

    input.addEventListener("blur", () => setTimeout(closeMenu, 150));
  }

  for (const [inputId, listId, entity] of [
    ["country-filter", "country-options", "countries"],
    ["license-filter", "license-options", "licenses"],
    ["language-filter", "language-options", "languages"],
  ]) {
    let timer;
    let revision = 0;
    $(inputId).addEventListener("input", () => {
      clearTimeout(timer);
      const ticket = ++revision;
      const value = $(inputId).value.trim();
      if (value.length < 2 || (!hasDirectory(entity) && (!status?.search_ready || status?.search_coverage?.entities?.[entity]?.ready === false))) {
        return;
      }
      timer = setTimeout(async () => {
        try {
          const { data } = await request(`/v1/${entity}`, {
            search: value,
            search_field: "title",
            per_page: "10",
            select: "id,display_name",
          });
          if (ticket !== revision) return;
          $(listId).replaceChildren(
            ...data.results.map(r => {
              const option = node("option");
              option.value = directoryValue(entity, r.id);
              option.label = r.display_name;
              return option;
            })
          );
        } catch {
          if (ticket === revision) $(listId).replaceChildren();
        }
      }, 300);
    });
  }
}

function saveQuery() {
  const params = new URLSearchParams();
  for (const id of stateFields) {
    const el = $(id);
    if (!el) continue;
    const v = el.type === "checkbox" ? (el.checked ? "1" : "") : el.value;
    if (v) params.set(id, v);
  }
  if (dataMode === "baseline" || dataMode === "overlay_only") {
    params.set("data-mode", dataMode);
  }
  const qStr = params.toString();
  history.replaceState(null, "", (qStr ? "?" + qStr : location.pathname) + location.hash);
}

function restoreQuery(searchStr = location.search) {
  const params = new URLSearchParams(searchStr);
  for (const id of stateFields) {
    const value = params.get(id);
    const el = $(id);
    if (el && value !== null) {
      if (el.options && ![...el.options].some(option => option.value === value)) {
        if (Object.values(taxonomyControls).includes(id)) {
          const option = node("option", value);
          option.value = value;
          el.append(option);
        } else {
          continue;
        }
      }
      if (el.type === "checkbox") el.checked = value === "1";
      else el.value = value;
    }
  }
  const urlMode = params.get("data-mode");
  if ($("data-source")?.value === "arxiv") {
    setDataMode("arxiv", false);
  } else if (urlMode === "baseline" || urlMode === "overlay_only") {
    setDataMode(urlMode, false);
  } else {
    setDataMode("merged", false);
  }
}

async function createExport(selected, customIds = null) {
  try {
    if (!customIds && $("entity").value !== "works") throw new Error("请先查询文献结果。");
    const payload = {
      source: customIds ? "openalex" : $("data-source").value,
      formats: [$("export-format").value],
    };
    if (customIds) {
      if (!customIds.length) throw new Error("没有可导出的文献标识。");
      payload.identifiers = customIds;
    } else if (selected) {
      if (!selectedWorks.size) throw new Error("请勾选需要导出的文献。");
      payload.identifiers = [...selectedWorks];
    } else {
      if (!lastQuery) throw new Error("请先完成一次文献查询。");
      payload.query = lastQuery;
    }
    if ($("export-select").value.trim()) payload.select = $("export-select").value.trim();
    if ($("export-columns").value.trim()) payload.csv_fields = $("export-columns").value.split(",").map(x => x.trim());
    await request("/v1/exports", null, payload);
    workbench.open("exports", true);
    await refreshExports();
    toast("已提交服务端导出任务");
  } catch (error) {
    if (error?.status === 401) {
      $("workspace").hidden = true;
      $("connection").hidden = false;
      $("api-key")?.focus();
    }
    message(error.message);
  }
}

async function downloadExport(job, name) {
  try {
    const res = await fetch(`/v1/exports/${job}/files/${encodeURIComponent(name)}`, {
      headers: key ? { "X-API-Key": key } : {},
    });
    if (!res.ok) throw new Error("文件下载失败，请刷新任务后重试。");
    const url = URL.createObjectURL(await res.blob());
    const a = node("a");
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (error?.status === 401) {
      $("workspace").hidden = true;
      $("connection").hidden = false;
      $("api-key")?.focus();
    }
    message(error.message);
  }
}

async function refreshExports() {
  if ($("workspace").hidden) return;
  try {
    const { data } = await request("/v1/exports");
    const root = $("export-jobs");
    root.replaceChildren();
    const names = { queued: "排队", running: "运行中", paused: "暂停", cancelled: "已取消", failed: "失败", completed: "已完成" };
    if (!data.results?.length) {
      root.append(node("p", "当前暂无服务端导出任务。", "muted small"));
      return;
    }
    for (const job of data.results) {
      const row = node("article", undefined, "wb-card");
      row.dataset.jobId = job.id;
      const head = node("div", undefined, "wb-card-head");
      head.append(
        node("strong", `任务 ${job.id.slice(-8)} · ${new Date(job.created * 1000).toLocaleString("zh-CN")}`),
        node(
          "span",
          names[job.state] || job.state,
          job.state === "completed" ? "badge badge-ok" : job.state === "failed" ? "badge badge-crit" : "badge badge-info"
        )
      );
      row.append(
        head,
        node("p", `已导出 ${fmt(job.exported)} 篇 · 缺 DOI ${fmt(job.missing_doi)} · 版本 ${job.generation}`, "muted small")
      );
      if (job.error) row.append(node("p", job.error, "wb-alert"));
      const acts = node("div", undefined, "detail-actions");
      if (!["completed", "cancelled", "failed", "paused"].includes(job.state)) {
        acts.append(
          button("取消任务", async () => {
            try {
              await request(`/v1/exports/${job.id}/cancel`, null, {});
              refreshExports();
            } catch (error) {
              message(error.message);
            }
          }, "btn btn-xs")
        );
      }
      if (["cancelled", "paused", "failed"].includes(job.state)) {
        acts.append(
          button("恢复任务", async () => {
            try {
              await request(`/v1/exports/${job.id}/resume`, null, {});
              refreshExports();
            } catch (error) {
              message(error.message);
            }
          }, "btn btn-xs btn-primary")
        );
      }
      for (const f of job.files) acts.append(button(`下载 ${f.name}`, () => downloadExport(job.id, f.name), "btn btn-xs"));
      if (job.state === "completed") acts.append(button("下载 manifest.json", () => downloadExport(job.id, "manifest.json"), "btn btn-xs btn-ghost"));
      row.append(acts);
      root.append(row);
    }
  } catch (error) {
    $("export-note").textContent = error.message;
  }
}

function updateSource() {
  const arxiv = $("data-source").value === "arxiv";
  if ($("arxiv-inline-bar")) $("arxiv-inline-bar").hidden = !arxiv;
  $("arxiv-category").disabled = !arxiv;
  $("arxiv-author").disabled = !arxiv;

  document.querySelectorAll("[data-data-mode]").forEach(b => {
    const targetMode = arxiv ? "arxiv" : dataMode === "arxiv" ? "merged" : dataMode;
    b.classList.toggle("active", b.dataset.dataMode === targetMode);
  });
  if (!arxiv && dataMode === "arxiv") dataMode = "merged";

  if (arxiv) {
    $("entity").value = "works";
    $("entity").disabled = true;
    $("search-scope").disabled = true;
    $("advanced-filters").hidden = true;
    for (const id of ["year", "sort"]) $(id).disabled = false;
    for (const option of $("search-field").options) {
      option.disabled = !["all", "title", "abstract", "author"].includes(option.value);
    }
    if ($("search-field").selectedOptions[0]?.disabled) $("search-field").value = "all";
    $("sort").options[1].textContent = "首次提交：从新到旧";
    $("sort").options[2].disabled = true;
    if ($("sort").options[3]) $("sort").options[3].disabled = true;
    if ($("fold-versions")) {
      $("fold-versions").disabled = true;
      $("fold-versions").checked = false;
    }
    if (["cited_by_count:desc", "group_cited_by_groups:desc"].includes($("sort").value)) $("sort").value = "";
    $("query").placeholder = "输入 arXiv 题名、作者或 arXiv ID";
    $("coverage-note").textContent = status?.arxiv?.ready
      ? `arXiv ${fmt(status.arxiv.count)} 篇 · ${status.arxiv.min_year}+ · ${status.arxiv.release}`
      : "arXiv 来源尚未发布或不可用";
  } else {
    $("entity").disabled = dataMode === "overlay_only";
    $("advanced-filters").hidden = false;
    $("search-scope").disabled = $("entity").value !== "works" || dataMode === "overlay_only";
    $("sort").options[1].textContent = "年份：从新到旧";
    $("sort").options[2].disabled = $("entity").value !== "works";
    const foldingReady = !!status?.version_groups?.search_folding && $("entity").value === "works" && dataMode !== "overlay_only";
    if ($("sort").options[3]) $("sort").options[3].disabled = !foldingReady;
    if ($("fold-versions")) {
      $("fold-versions").disabled = !foldingReady;
      if (!foldingReady) $("fold-versions").checked = false;
    }
    $("query").placeholder =
      dataMode === "overlay_only"
        ? "输入关键词检索最新增量，或留空直接点击「检索」浏览最新入库文献"
        : "输入题名、摘要关键词、DOI、W-ID、OVL:... 或 arXiv ID";
  }
}

async function searchArxiv(more, revision, t0 = performance.now()) {
  if (!status?.arxiv?.ready) throw new Error("arXiv 来源尚未发布或暂不可用。");
  const value = $("query").value.trim();
  if (!more) {
    selectedWorks.clear();
    loadedWorks.clear();
    lastQuery = null;
    lastSearchTerms = value;
    saveQuery();
    if (/^(arxiv:|https?:\/\/arxiv.org\/abs\/|\d{4}\.\d{4,5}(v\d+)?$|[a-z-]+\/\d{7})/i.test(value)) {
      await loadArxiv(value, true);
      return;
    }
  }
  const params = more
    ? { ...nextResults.params, cursor: nextResults.cursor }
    : {
        search: value,
        search_field: $("search-field").value,
        year: $("year").value.trim(),
        category: $("arxiv-category").value.trim(),
        author_search: $("arxiv-author").value.trim(),
        per_page: "20",
        sort: $("sort").value ? "submitted:desc" : "relevance",
      };
  const route = "/v1/arxiv/works";
  if (!more) $("results").replaceChildren(renderSkeletons(3));
  const { data } = await request(route, params);
  if (revision !== searchRevision) return;
  lastQuery = { route, params: Object.fromEntries(Object.entries(params).filter(([k]) => !["per_page", "cursor"].includes(k))) };
  if (!more) $("results").replaceChildren();
  for (const r of data.results) $("results").append(card(r, "works"));
  if (!data.results.length && !more) $("results").append(node("p", "没有匹配的 arXiv 记录。", "empty"));
  $("result-count").textContent = `${fmt(data.meta.count)} 条 · arXiv`;
  const elapsed = Math.max(1, Math.round(performance.now() - t0));
  if ($("query-timing")) $("query-timing").textContent = `${elapsed} ms`;
  if (!more) {
    recordSearchHistory({ label: `arXiv · ${value || $("arxiv-category").value.trim() || "检索"}`, search: location.search || "?" });
  }
  nextResults = data.meta.next_cursor ? { route, params, cursor: data.meta.next_cursor } : null;
  $("more-results").hidden = !nextResults;
}

async function loadArxiv(value, replaceResults = false, preferPublication = true, fromBack = false) {
  const ticket = ++detailRequest;
  edgeRequest++;
  try {
    const response = await request("/v1/arxiv/lookup", { identifier: value });
    if (ticket !== detailRequest) return;
    const preprint = response.data;
    let preferred = preprint.version_links?.preferred_openalex_id;
    if (preferPublication && preferred && status?.version_groups?.ready) {
      const seed = preprint.version_links.confirmed.find(v => v.kind === "preprint");
      const group = (await request(`/v1/works/${seed?.openalex_id || preferred}/version-group`)).data;
      if (ticket !== detailRequest) return;
      if (seed && preprint.version_links.confirmed.length > 1) {
        preferred = group.state === "confirmed" ? group.preferred_openalex_id : null;
      }
      if (group.automatic_display_allowed === false) preferred = null;
    }
    if (preferPublication && preferred) {
      await loadDetail("works", preferred, "openalex", false, false, null, fromBack);
      if (record?.id?.endsWith(preferred)) {
        $("detail").prepend(button("当前为已确认发表版 · 切换到 arXiv 预印本", () => loadArxiv(value, false, false), "btn btn-xs"));
      }
    } else {
      record = preprint;
      recordText = response.text;
      recordEntity = "arxiv";
      edgeCursor = null;
      if (!fromBack) {
        pushBreadcrumb({ entity: "arxiv", id: preprint.id, title: preprint.title || preprint.id });
      }
      renderDetail();
    }
    if (replaceResults) {
      $("results").replaceChildren(card(preprint, "works"));
      $("result-count").textContent = "1 条 · arXiv 精确定位";
    }
    updateSelection();
  } catch (error) {
    if (ticket === detailRequest) message(error.message);
  }
}

const citationNetwork = initCitationNetwork({
  request,
  status: () => status,
  publicLithubUrl: () => publicLithubUrl,
  toast,
  onBasketChanged: () => workbench?.refreshBadge(),
  openDetailInSearch: workId => {
    switchView("search");
    loadDetail("works", workId);
  },
  onFocalChanged: focalId => {
    if (activeView === "network" && focalId) {
      history.replaceState(null, "", `${location.pathname}${location.search}#view=network&id=${encodeURIComponent(focalId)}`);
    }
  },
});

const workbench = initWorkbench({
  request,
  status: () => status,
  capabilities: () => capabilities,
  switchView,
  refreshExports,
  openCitationNetwork,
  loadDetail: (entity, id) => {
    switchView("search");
    loadDetail(entity, id);
  },
  toast,
  createServerExport: ids => createExport(true, ids),
  applyHistory: searchStr => {
    switchView("search");
    for (const id of stateFields) {
      const el = $(id);
      if (!el) continue;
      if (el.type === "checkbox") el.checked = false;
      else if (el.options) el.selectedIndex = 0;
      else el.value = "";
    }
    history.replaceState(null, "", searchStr);
    restoreQuery(searchStr);
    if ([...$("advanced-filters").querySelectorAll("input,select")].some(el => (el.type === "checkbox" ? el.checked : el.value))) {
      $("advanced-filters").open = true;
    }
    chooseEntity($("entity").value);
    invalidateQuery();
    search(null);
  },
});

// Wire Left Observatory Rail view navigation
for (const btn of document.querySelectorAll(".nav-item[data-view]")) {
  btn.addEventListener("click", () => {
    const v = btn.dataset.view;
    switchView(v);
    if (v === "workbench") workbench.open(workbench.activeTab() || "batch", false);
  });
}

// Wire Workbench sub-tabs
for (const btn of document.querySelectorAll("[data-workbench-tab]")) {
  btn.addEventListener("click", () => workbench.open(btn.dataset.workbenchTab, true));
}

// Wire 3-way Snapshot/Overlay/arXiv data-mode segmented buttons
for (const btn of document.querySelectorAll("[data-data-mode]")) {
  btn.addEventListener("click", () => {
    const nextMode = btn.dataset.dataMode;
    if (nextMode === dataMode) return;
    setDataMode(nextMode, true);
    invalidateQuery();
    selectedWorks.clear();
    loadedWorks.clear();
    saveQuery();
    if (nextMode === "overlay_only" && !$("query").value.trim()) {
      search(null);
    }
  });
}

// Wire Quick Export button in Search Results toolbar
$("btn-goto-export")?.addEventListener("click", () => {
  workbench.open("exports", true);
});

// Wire Global Topbar Quick Jump Form
$("quick-jump-form")?.addEventListener("submit", e => {
  e.preventDefault();
  const q = ($("quick-jump-input")?.value || "").trim();
  if (!q) return;
  const idCand = identifier(q, "works");
  if (activeView === "network" && idCand && idCand.entity === "works") {
    openCitationNetwork(idCand.value);
    return;
  }
  switchView("search");
  if (dataMode === "arxiv") setDataMode("merged", true);
  $("query").value = q;
  invalidateQuery();
  search(null);
});

// Keyboard shortcut: press '/' outside inputs to focus active search box
document.addEventListener("keydown", e => {
  if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const tag = document.activeElement?.tagName;
    if (!["INPUT", "TEXTAREA", "SELECT"].includes(tag) && !$("workspace").hidden) {
      e.preventDefault();
      const targetInput = activeView === "search" ? $("query") : activeView === "network" ? $("network-seed-input") : $("quick-jump-input");
      targetInput?.focus();
      targetInput?.select?.();
    }
  }
});

// Entity selector & form controls
for (const [value, label] of Object.entries(labels)) {
  const option = node("option", label);
  option.value = value;
  $("entity").append(option);
}

$("domain-filter").addEventListener("change", () => {
  $("field-filter").value = "";
  $("subfield-filter").value = "";
  loadTaxonomy();
});
$("field-filter").addEventListener("change", () => {
  $("subfield-filter").value = "";
  loadTaxonomy();
});
$("entity").addEventListener("change", () => {
  chooseEntity($("entity").value);
  invalidateQuery();
});
$("connect-form").addEventListener("submit", connect);
$("search-form").addEventListener("submit", event => search(event));
$("more-results").addEventListener("click", () => search(null, true));
$("refresh-status").addEventListener("click", () =>
  refreshStatus()
    .then(() => {
      message();
      if (activeView === "foundation") switchView("foundation", false);
      toast("已刷新快照与增量状态");
    })
    .catch(error => message(error.message))
);
$("disconnect").addEventListener("click", () => {
  sessionStorage.removeItem("openalex-key");
  location.reload();
});
$("search-form").addEventListener("input", invalidateQuery);
$("oa-only")?.addEventListener("change", () => {
  invalidateQuery();
  saveQuery();
});
$("fold-versions")?.addEventListener("change", () => {
  invalidateQuery();
  saveQuery();
});
$("clear-filters").addEventListener("click", () => {
  for (const id of stateFields) {
    if (["entity", "query", "data-source"].includes(id)) continue;
    const el = $(id);
    if (!el) continue;
    if (el.type === "checkbox") el.checked = false;
    else if (el.options) el.selectedIndex = 0;
    else el.value = "";
  }
  if (dataMode === "baseline" || dataMode === "overlay_only") {
    setDataMode("merged", true);
  }
  chooseEntity($("entity").value);
  invalidateQuery();
  saveQuery();
  message();
  $("query").focus();
});
$("select-page").addEventListener("click", () => {
  for (const id of loadedWorks) selectedWorks.add(id);
  for (const box of $("results").querySelectorAll("input[type=checkbox]")) box.checked = true;
  updateSelection();
});
$("export-query").addEventListener("click", () => createExport(false));
$("export-selected").addEventListener("click", () => createExport(true));
$("refresh-exports").addEventListener("click", refreshExports);
$("data-source").addEventListener("change", () => {
  setDataMode($("data-source").value === "arxiv" ? "arxiv" : "merged", false);
  chooseEntity("works");
  invalidateQuery();
  selectedWorks.clear();
  loadedWorks.clear();
  $("results").replaceChildren();
  $("result-count").textContent = "尚未检索";
  if ($("query-timing")) $("query-timing").textContent = "";
  updateSelection();
  saveQuery();
});
$("export-panel").addEventListener("toggle", () => {
  if ($("export-panel").open && !$("export-panel").hidden) refreshExports();
});

bindAutocomplete();
restoreQuery();
if ([...$("advanced-filters").querySelectorAll("input,select")].some(el => (el.type === "checkbox" ? el.checked : el.value))) {
  $("advanced-filters").open = true;
}
updateSelection();

async function initializeConnection() {
  await connect();
  if (!$("workspace").hidden) {
    refreshExports();
  }
}

initializeConnection();
setInterval(() => {
  if (!$("workspace").hidden && activeView === "workbench" && !$("export-panel").hidden && !document.hidden) {
    refreshExports();
  }
}, 5000);
