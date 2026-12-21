/**
 * Pure SVG Chart & Progress Widgets for OpenAlex Local (Strict CSP, DOM API only).
 */

const SVG_NS = "http://www.w3.org/2000/svg";

export function svgEl(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") {
      el.addEventListener(k.slice(2).toLowerCase(), v);
    } else {
      el.setAttribute(k, String(v));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    if (typeof child === "string" || typeof child === "number") {
      el.appendChild(document.createTextNode(String(child)));
    } else {
      el.appendChild(child);
    }
  }
  return el;
}

export function renderProgressBar({ ratio = 0, tone = "ok", width = 180, height = 7 }) {
  const clamped = Math.max(0, Math.min(1, Number(ratio) || 0));
  const fillW = Math.max(clamped > 0 ? 3 : 0, Math.round(width * clamped));
  return svgEl(
    "svg",
    { viewBox: `0 0 ${width} ${height}`, class: `pbar-svg pbar-${tone}`, preserveAspectRatio: "none" },
    svgEl("rect", { x: 0, y: 0, width, height, rx: 3.5, class: "pbar-track" }),
    svgEl("rect", { x: 0, y: 0, width: fillW, height, rx: 3.5, class: "pbar-fill" })
  );
}

const DONUT_CLASSES = ["donut-c1", "donut-c2", "donut-c3", "donut-c4", "donut-c5", "donut-c6"];

export function renderDonutWidget({ slices = [], centerValue = "", centerLabel = "", size = 128 }) {
  const valid = slices
    .map((s, idx) => ({
      label: s.label || "—",
      value: Math.max(0, Number(s.value) || 0),
      cls: s.cls || DONUT_CLASSES[idx % DONUT_CLASSES.length],
    }))
    .filter(s => s.value > 0);

  const total = valid.reduce((acc, s) => acc + s.value, 0);
  const stroke = 13;
  const pad = 5;
  const r = (size - stroke * 2 - pad * 2) / 2;
  const cx = size / 2;
  const cy = size / 2;
  const circ = 2 * Math.PI * r;

  const rings = [svgEl("circle", { cx, cy, r, class: "gauge-track", "stroke-width": stroke, fill: "none" })];
  if (total > 0) {
    let accLen = 0;
    for (const seg of valid) {
      const segLen = (seg.value / total) * circ;
      const gap = valid.length > 1 ? Math.min(2, segLen * 0.12) : 0;
      const drawLen = Math.max(0.6, segLen - gap);
      const circle = svgEl("circle", {
        cx,
        cy,
        r,
        fill: "none",
        "stroke-width": stroke,
        "stroke-dasharray": `${drawLen.toFixed(2)} ${(circ - drawLen).toFixed(2)}`,
        "stroke-dashoffset": (-accLen).toFixed(2),
        transform: `rotate(-90 ${cx} ${cy})`,
        class: seg.cls,
      });
      circle.appendChild(svgEl("title", {}, `${seg.label}: ${seg.value.toLocaleString("zh-CN")}`));
      rings.push(circle);
      accLen += segLen;
    }
  }
  rings.push(
    svgEl("text", { x: cx, y: cy - 1, "text-anchor": "middle", class: "donut-center-val" }, centerValue),
    svgEl("text", { x: cx, y: cy + 14, "text-anchor": "middle", class: "donut-center-lbl" }, centerLabel)
  );

  const box = document.createElement("div");
  box.className = "donut-box";
  const svgNode = svgEl("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, class: "donut-svg" }, rings);

  const legend = document.createElement("div");
  legend.className = "legend-list";
  for (const seg of valid) {
    const row = document.createElement("div");
    row.className = "legend-row";
    const left = document.createElement("div");
    left.className = "legend-left";
    const sw = document.createElement("span");
    sw.className = `legend-swatch swatch-${seg.cls}`;
    const lbl = document.createElement("span");
    lbl.textContent = seg.label;
    left.append(sw, lbl);

    const val = document.createElement("span");
    val.className = "mono small muted";
    const pct = total > 0 ? ((seg.value / total) * 100).toFixed(1) : "0.0";
    val.textContent = `${seg.value.toLocaleString("zh-CN")} (${pct}%)`;
    row.append(left, val);
    legend.append(row);
  }

  box.append(svgNode, legend);
  return box;
}
