/**
 * Geometric Linear Vector Icon Library for OpenAlex Local (Strict CSP, zero external fonts, DOM API only).
 */

const SVG_NS = "http://www.w3.org/2000/svg";

const ICON_PATHS = {
  compass: [
    ["circle", { cx: 12, cy: 12, r: 9.5 }],
    ["polygon", { points: "16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" }],
  ],
  search: [
    ["circle", { cx: 11, cy: 11, r: 7.5 }],
    ["line", { x1: 21, y1: 21, x2: 16.35, y2: 16.35 }],
  ],
  network: [
    ["circle", { cx: 12, cy: 12, r: 3 }],
    ["circle", { cx: 4.5, cy: 6.5, r: 2.2 }],
    ["circle", { cx: 4.5, cy: 17.5, r: 2.2 }],
    ["circle", { cx: 19.5, cy: 6.5, r: 2.2 }],
    ["circle", { cx: 19.5, cy: 17.5, r: 2.2 }],
    ["line", { x1: 6.4, y1: 7.7, x2: 9.5, y2: 10.3 }],
    ["line", { x1: 6.4, y1: 16.3, x2: 9.5, y2: 13.7 }],
    ["line", { x1: 14.5, y1: 10.3, x2: 17.6, y2: 7.7 }],
    ["line", { x1: 14.5, y1: 13.7, x2: 17.6, y2: 16.3 }],
  ],
  users: [
    ["path", { d: "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" }],
    ["circle", { cx: 9, cy: 7, r: 4 }],
    ["path", { d: "M23 21v-2a4 4 0 0 0-3-3.87" }],
    ["path", { d: "M16 3.13a4 4 0 0 1 0 7.75" }],
  ],
  layers: [
    ["polygon", { points: "12 2 2 7 12 12 22 7 12 2" }],
    ["polyline", { points: "2 17 12 22 22 17" }],
    ["polyline", { points: "2 12 12 17 22 12" }],
  ],
  database: [
    ["ellipse", { cx: 12, cy: 5, rx: 8.5, ry: 3 }],
    ["path", { d: "M20.5 12c0 1.66-3.8 3-8.5 3s-8.5-1.34-8.5-3" }],
    ["path", { d: "M3.5 5v14c0 1.66 3.8 3 8.5 3s8.5-1.34 8.5-3V5" }],
  ],
  book: [
    ["path", { d: "M2 4.5A2.5 2.5 0 0 1 4.5 2H11v18H4.5A2.5 2.5 0 0 0 2 22.5z" }],
    ["path", { d: "M22 4.5A2.5 2.5 0 0 0 19.5 2H13v18h6.5a2.5 2.5 0 0 1 2.5 2.5z" }],
  ],
  bookmark: [
    ["path", { d: "M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" }],
  ],
  download: [
    ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }],
    ["polyline", { points: "7 10 12 15 17 10" }],
    ["line", { x1: 12, y1: 15, x2: 12, y2: 3 }],
  ],
  activity: [
    ["polyline", { points: "22 12 18 12 15 21 9 3 6 12 2 12" }],
  ],
  filter: [
    ["polygon", { points: "22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" }],
  ],
  external: [
    ["path", { d: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" }],
    ["polyline", { points: "15 3 21 3 21 9" }],
    ["line", { x1: 10, y1: 14, x2: 21, y2: 3 }],
  ],
  sparkles: [
    ["path", { d: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" }],
    ["path", { d: "M19 16l.9 2.1L22 19l-2.1.9L19 22l-.9-2.1L16 19l2.1-.9L19 16z" }],
  ],
  sun: [
    ["circle", { cx: 12, cy: 12, r: 4.5 }],
    ["line", { x1: 12, y1: 1.5, x2: 12, y2: 3.5 }],
    ["line", { x1: 12, y1: 20.5, x2: 12, y2: 22.5 }],
    ["line", { x1: 4.5, y1: 4.5, x2: 6, y2: 6 }],
    ["line", { x1: 18, y1: 18, x2: 19.5, y2: 19.5 }],
    ["line", { x1: 1.5, y1: 12, x2: 3.5, y2: 12 }],
    ["line", { x1: 20.5, y1: 12, x2: 22.5, y2: 12 }],
    ["line", { x1: 4.5, y1: 19.5, x2: 6, y2: 18 }],
    ["line", { x1: 18, y1: 6, x2: 19.5, y2: 4.5 }],
  ],
  moon: [
    ["path", { d: "M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" }],
  ],
  help: [
    ["circle", { cx: 12, cy: 12, r: 9.5 }],
    ["path", { d: "M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2.5-3 4" }],
    ["line", { x1: 12, y1: 17.5, x2: 12.01, y2: 17.5 }],
  ],
  refresh: [
    ["polyline", { points: "23 4 23 10 17 10" }],
    ["path", { d: "M20.49 15a9 9 0 1 1-2.12-9.36L23 10" }],
  ],
  zoomIn: [
    ["circle", { cx: 11, cy: 11, r: 7.5 }],
    ["line", { x1: 21, y1: 21, x2: 16.35, y2: 16.35 }],
    ["line", { x1: 11, y1: 8, x2: 11, y2: 14 }],
    ["line", { x1: 8, y1: 11, x2: 14, y2: 11 }],
  ],
  zoomOut: [
    ["circle", { cx: 11, cy: 11, r: 7.5 }],
    ["line", { x1: 21, y1: 21, x2: 16.35, y2: 16.35 }],
    ["line", { x1: 8, y1: 11, x2: 14, y2: 11 }],
  ],
};

export function icon(name, { size = 14.5, cls = "" } = {}) {
  const shapes = ICON_PATHS[name] || ICON_PATHS.compass;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.85");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", cls ? `lat-icon ${cls}` : "lat-icon");

  for (const [tag, attrs] of shapes) {
    const child = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      child.setAttribute(k, String(v));
    }
    svg.appendChild(child);
  }
  return svg;
}

export function hydrateIcons(root = document) {
  for (const slot of root.querySelectorAll("[data-icon]")) {
    const name = slot.getAttribute("data-icon");
    if (!name) continue;
    slot.replaceChildren(icon(name));
  }
}
