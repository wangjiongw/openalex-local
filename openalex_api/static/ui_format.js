/**
 * Pure formatting, citation generation, location extraction, LitHub cross-linking, and SVG helpers.
 * Zero innerHTML or inline styles to remain strictly compatible with CSP.
 */

export const fmt = n => (n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toLocaleString("zh-CN"));

export function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined && text !== null) el.textContent = String(text);
  if (cls) el.className = cls;
  return el;
}

export function button(text, action, cls = "btn") {
  const el = node("button", text, cls);
  el.type = "button";
  if (action) el.addEventListener("click", action);
  return el;
}

export function safeLink(url, text, cls) {
  try {
    const u = new URL(url);
    if (!["http:", "https:"].includes(u.protocol)) return node("span", text, cls);
    const a = node("a", text, cls);
    a.href = u.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  } catch {
    return node("span", text, cls);
  }
}

export function shortId(id) {
  return String(id || "").replace(/^https?:\/\/(?:api\.)?openalex\.org\//i, "");
}

export function cleanDoi(raw) {
  if (!raw) return "";
  return String(raw).trim().replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "").replace(/^doi:\s*/i, "");
}

export function formatEndpointHost(rawUrl) {
  if (!rawUrl) return "";
  try {
    const u = new URL(rawUrl);
    return u.host + (u.pathname && u.pathname !== "/" ? u.pathname : "");
  } catch {
    return "";
  }
}

export function buildLithubLinks(publicLithubUrl, rec) {
  if (!publicLithubUrl || !rec || typeof rec !== "object") {
    return { readerUrl: "", paperUrl: "", elhId: "" };
  }
  let base = "";
  try {
    const u = new URL(publicLithubUrl);
    if (!["http:", "https:"].includes(u.protocol)) return { readerUrl: "", paperUrl: "", elhId: "" };
    base = u.href.replace(/\/+$/, "");
  } catch {
    return { readerUrl: "", paperUrl: "", elhId: "" };
  }
  const enr = rec.lithub_enrichment && typeof rec.lithub_enrichment === "object" ? rec.lithub_enrichment : null;
  const elhId = enr?.elh_id ? String(enr.elh_id).trim() : "";
  const docId = enr?.doc_id ? String(enr.doc_id).trim() : "";
  const doi = cleanDoi(rec.doi);
  const sid = shortId(rec.id);
  const targetToken = elhId || docId || doi || sid;
  if (!targetToken) return { readerUrl: "", paperUrl: "", elhId };
  const readerUrl = enr?.fulltext_available ? `${base}/#reader=${encodeURIComponent(elhId || doi || sid)}` : "";
  const paperUrl = enr || sid.startsWith("OVL:") ? `${base}/#paper=${encodeURIComponent(targetToken)}` : "";
  return { readerUrl, paperUrl, elhId };
}

export function reconstructAbstract(inverted) {
  if (!inverted || typeof inverted !== "object" || Array.isArray(inverted)) return null;
  const words = [];
  for (const [word, offsets] of Object.entries(inverted)) {
    if (!Array.isArray(offsets)) return null;
    for (const offset of offsets) {
      if (typeof offset !== "number" || !Number.isFinite(offset)) return null;
      words.push([offset, word]);
    }
  }
  if (!words.length) return null;
  words.sort((a, b) => a[0] - b[0]);
  return words.map(x => x[1]).join(" ");
}

export function highlightFragment(text, query) {
  const frag = document.createDocumentFragment();
  const str = String(text || "");
  const terms = String(query || "")
    .trim()
    .split(/[\s,;"'()]+/)
    .map(t => t.trim())
    .filter(t => t.length >= 2 && !/^(and|or|not)$/i.test(t))
    .slice(0, 8);
  if (!str || !terms.length) {
    frag.append(document.createTextNode(str));
    return frag;
  }
  const escaped = terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`(${escaped.join("|")})`, "gi");
  let last = 0;
  for (const match of str.matchAll(re)) {
    const idx = match.index ?? 0;
    if (idx > last) frag.append(document.createTextNode(str.slice(last, idx)));
    frag.append(node("mark", match[0], "hl"));
    last = idx + match[0].length;
  }
  if (last < str.length) frag.append(document.createTextNode(str.slice(last)));
  return frag;
}

function recordAuthors(rec) {
  if (rec?.source === "arxiv") {
    if (Array.isArray(rec.authors_parsed) && rec.authors_parsed.length) {
      return rec.authors_parsed.map(p => [p[1], p[0]].filter(Boolean).join(" ").trim()).filter(Boolean);
    }
    return String(rec.authors || "").split(/\s*,\s*|\s+and\s+/i).filter(Boolean);
  }
  return (rec?.authorships || [])
    .map(a => a.author?.display_name || a.raw_author_name)
    .filter(Boolean);
}

function citeKey(rec) {
  const authors = recordAuthors(rec);
  const first = (authors[0] || "work").split(/\s+/).pop().replace(/[^a-zA-Z0-9]/g, "") || "work";
  const year = rec?.publication_year || (rec?.first_submitted || "").slice(0, 4) || "nd";
  const idPart = shortId(rec?.id || rec?.arxiv_id || "").replace(/[^a-zA-Z0-9]/g, "").slice(-6) || "id";
  return `${first.toLowerCase()}${year}_${idPart}`;
}

export function formatBibtex(rec) {
  const type = rec?.source === "arxiv" || rec?.type === "preprint" ? "misc" : rec?.type === "book" ? "book" : "article";
  const authors = recordAuthors(rec).join(" and ");
  const title = rec?.title || rec?.display_name || "";
  const year = rec?.publication_year || (rec?.first_submitted || "").slice(0, 4) || "";
  const venue = rec?.source === "arxiv" ? `arXiv:${rec.arxiv_id || ""}` : rec?.primary_location?.source?.display_name || "";
  const doi = cleanDoi(rec?.doi);
  const bib = rec?.biblio || {};
  const pages = bib.first_page && bib.last_page ? `${bib.first_page}--${bib.last_page}` : bib.first_page || "";
  const lines = [`@${type}{${citeKey(rec)},`];
  if (title) lines.push(`  title = {${title.replace(/[{}]/g, "")}},`);
  if (authors) lines.push(`  author = {${authors.replace(/[{}]/g, "")}},`);
  if (year) lines.push(`  year = {${year}},`);
  if (venue) lines.push(`  ${type === "article" ? "journal" : "howpublished"} = {${venue.replace(/[{}]/g, "")}},`);
  if (bib.volume) lines.push(`  volume = {${bib.volume}},`);
  if (bib.issue) lines.push(`  number = {${bib.issue}},`);
  if (pages) lines.push(`  pages = {${pages}},`);
  if (doi) lines.push(`  doi = {${doi}},`);
  const url = rec?.url || (doi ? `https://doi.org/${doi}` : rec?.id || "");
  if (url) lines.push(`  url = {${url}}`);
  lines.push("}");
  return lines.join("\n");
}

export function formatApa(rec) {
  const authors = recordAuthors(rec);
  const authorText =
    authors.length > 6
      ? `${authors.slice(0, 6).join(", ")}, ... ${authors[authors.length - 1]}`
      : authors.join(", ");
  const year = rec?.publication_year || (rec?.first_submitted || "").slice(0, 4) || "n.d.";
  const title = rec?.title || rec?.display_name || shortId(rec?.id);
  const venue = rec?.source === "arxiv" ? `arXiv preprint arXiv:${rec.arxiv_id || ""}` : rec?.primary_location?.source?.display_name || "";
  const doi = cleanDoi(rec?.doi);
  const parts = [authorText ? `${authorText}.` : "", `(${year}).`, `${title}.`, venue ? `${venue}.` : "", doi ? `https://doi.org/${doi}` : rec?.url || ""];
  return parts.filter(Boolean).join(" ");
}

export function formatRis(rec) {
  const ty = rec?.type === "book" ? "BOOK" : rec?.type === "preprint" || rec?.source === "arxiv" ? "UNPB" : "JOUR";
  const lines = [`TY  - ${ty}`];
  if (rec?.title || rec?.display_name) lines.push(`TI  - ${rec.title || rec.display_name}`);
  for (const a of recordAuthors(rec)) lines.push(`AU  - ${a}`);
  const year = rec?.publication_year || (rec?.first_submitted || "").slice(0, 4);
  if (year) lines.push(`PY  - ${year}`);
  const venue = rec?.source === "arxiv" ? "arXiv" : rec?.primary_location?.source?.display_name;
  if (venue) lines.push(`JO  - ${venue}`);
  const bib = rec?.biblio || {};
  if (bib.volume) lines.push(`VL  - ${bib.volume}`);
  if (bib.issue) lines.push(`IS  - ${bib.issue}`);
  if (bib.first_page) lines.push(`SP  - ${bib.first_page}`);
  if (bib.last_page) lines.push(`EP  - ${bib.last_page}`);
  const doi = cleanDoi(rec?.doi);
  if (doi) lines.push(`DO  - ${doi}`);
  if (rec?.id) lines.push(`UR  - ${rec.url || rec.id}`);
  lines.push("ER  - ");
  return lines.join("\n");
}

export async function copyText(text) {
  if (!text) return false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.className = "sr-only";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

const VERSION_RANK = { publishedVersion: 3, acceptedVersion: 2, submittedVersion: 1 };
const VERSION_LABELS = {
  publishedVersion: "正式发表版",
  acceptedVersion: "录用稿",
  submittedVersion: "预印本/投稿版",
};

export function extractLocations(rec) {
  if (!rec) return [];
  if (rec.source === "arxiv") {
    const items = [];
    if (rec.url) {
      items.push({
        label: "arXiv 摘要页",
        version: "预印本",
        license: rec.license || "",
        is_oa: true,
        landing_page_url: rec.url,
        pdf_url: rec.arxiv_id ? `https://arxiv.org/pdf/${rec.arxiv_id}.pdf` : "",
      });
    }
    return items;
  }
  const seen = new Set();
  const raw = [];
  const push = (loc, role) => {
    if (!loc || typeof loc !== "object") return;
    const pdf = loc.pdf_url || "";
    const landing = loc.landing_page_url || "";
    if (!pdf && !landing) return;
    const key = `${pdf}|${landing}`;
    if (seen.has(key)) return;
    seen.add(key);
    raw.push({
      role,
      label: loc.source?.display_name || (role === "best_oa" ? "最佳开放获取" : "来源位置"),
      version: VERSION_LABELS[loc.version] || loc.version || "",
      versionRank: VERSION_RANK[loc.version] || 0,
      license: loc.license || "",
      is_oa: !!loc.is_oa,
      pdf_url: pdf,
      landing_page_url: landing,
    });
  };
  push(rec.best_oa_location, "best_oa");
  push(rec.primary_location, "primary");
  for (const loc of rec.locations || []) push(loc, "other");
  if (rec.open_access?.oa_url) {
    const u = rec.open_access.oa_url;
    if (![...seen].some(k => k.includes(u))) {
      raw.push({
        role: "oa_url",
        label: "Open Access 链接",
        version: rec.open_access.oa_status || "",
        versionRank: 0,
        license: "",
        is_oa: !!rec.open_access.is_oa,
        pdf_url: /\.pdf(?:$|\?)/i.test(u) ? u : "",
        landing_page_url: /\.pdf(?:$|\?)/i.test(u) ? "" : u,
      });
    }
  }
  raw.sort((a, b) => (b.pdf_url ? 1 : 0) - (a.pdf_url ? 1 : 0) || (b.is_oa ? 1 : 0) - (a.is_oa ? 1 : 0) || b.versionRank - a.versionRank);
  return raw;
}

export function renderYearSparkline(countsByYear) {
  const rows = (countsByYear || [])
    .filter(r => r && typeof r.year === "number" && typeof r.cited_by_count === "number")
    .slice()
    .sort((a, b) => a.year - b.year)
    .slice(-12);
  if (!rows.length) return null;
  const max = Math.max(1, ...rows.map(r => r.cited_by_count));
  const width = 250;
  const height = 54;
  const padX = 4;
  const barGap = 4;
  const barW = Math.max(8, Math.floor((width - padX * 2 - barGap * (rows.length - 1)) / rows.length));
  const NS = "http://www.w3.org/2000/svg";
  const wrap = node("div", undefined, "sparkline-wrap");
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "sparkline-svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `年度被引趋势 (${rows[0].year}–${rows[rows.length - 1].year})`);
  rows.forEach((row, idx) => {
    const h = Math.max(2, Math.round((row.cited_by_count / max) * (height - 16)));
    const x = padX + idx * (barW + barGap);
    const y = height - 14 - h;
    const rect = document.createElementNS(NS, "rect");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(barW));
    rect.setAttribute("height", String(h));
    rect.setAttribute("rx", "2");
    rect.setAttribute("class", "sparkline-bar");
    const title = document.createElementNS(NS, "title");
    title.textContent = `${row.year} 年：${fmt(row.cited_by_count)} 次被引`;
    rect.append(title);
    svg.append(rect);
  });
  const axis = node("div", undefined, "sparkline-axis");
  axis.append(node("span", String(rows[0].year)), node("span", `峰值 ${fmt(max)}`), node("span", String(rows[rows.length - 1].year)));
  wrap.append(svg, axis);
  return wrap;
}

export function formatOverlayFreshness(overlay) {
  if (!overlay?.ready) return "";
  const parts = [];
  if (overlay.works_count > 0) parts.push(`增量 +${fmt(overlay.works_count)} 篇`);
  if (overlay.enrichment_count > 0) parts.push(`馆藏标签 ${fmt(overlay.enrichment_count)} 篇`);
  const updated = overlay.updated_at ? String(overlay.updated_at).slice(0, 10) : "";
  if (updated) parts.push(`更新 ${updated}`);
  return parts.length ? `Overlay：${parts.join(" · ")}` : "Overlay 已就绪";
}

export function extractLithubBadges(rec, overlayHitIds = null) {
  if (!rec || typeof rec !== "object") return [];
  const badges = [];
  const sid = shortId(rec.id);
  const enr = rec.lithub_enrichment && typeof rec.lithub_enrichment === "object" ? rec.lithub_enrichment : null;
  if (enr?.elh_id) {
    badges.push({
      text: String(enr.elh_id),
      cls: "elh-chip",
      title: "LitHub 正式馆藏编号（全文语料已入库）",
    });
  }
  const isOvl = sid.startsWith("OVL:") || !!enr?.in_overlay || (overlayHitIds instanceof Set && overlayHitIds.has(sid));
  if (isOvl) {
    const src = enr?.overlay_source ? ` · ${enr.overlay_source}` : "";
    badges.push({ text: `Overlay${src}`, cls: "tag overlay", title: "来自持续增量 Overlay（冻结快照之后新增或更新）" });
  }
  if (enr) {
    if (enr.fulltext_available) {
      const tip = [enr.bucket ? `分桶 ${enr.bucket}` : "", enr.year_release_id ? `版本 ${enr.year_release_id}` : "", enr.status || ""]
        .filter(Boolean)
        .join(" · ");
      badges.push({ text: "全文就绪", cls: "tag fulltext", title: tip || "LitHub 已采集并校验全文语料" });
    }
    if (enr.figure_count > 0) {
      badges.push({
        text: `图表 ${fmt(enr.figure_count)}`,
        cls: "tag dedup",
        title: enr.figures_bundled ? "LitHub 已归档图表资产" : "文献包含提取图表元数据",
      });
    }
    if (enr.has_alphaxiv_overview) {
      badges.push({ text: "alphaXiv 概览", cls: "tag dedup", title: "含 alphaXiv 结构化全文概览" });
    }
    if (enr.has_local_summary) {
      badges.push({ text: "本地总结", cls: "tag dedup", title: "含本地 LLM 结构化总结" });
    }
    if (enr.is_preprint_fallback) {
      badges.push({ text: "预印本占位", cls: "tag warn", title: "正式发表版暂受限，当前由免费预印本占位" });
    }
    const tags = Array.isArray(enr.domain_tags) ? enr.domain_tags : [];
    for (const t of tags.slice(0, 3)) {
      if (t) badges.push({ text: String(t), cls: "tag esks", title: enr.taxonomy_version ? `ESKS (${enr.taxonomy_version})` : "ESKS 学科分类" });
    }
  }
  return badges;
}
