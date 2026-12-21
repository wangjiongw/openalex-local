/**
 * Local workspace state: theme persistence, detail browsing breadcrumbs, search history, and saved work basket.
 */

const THEME_KEY = "lat_theme";
const LEGACY_ELH_THEME_KEY = "elh_theme";
const HISTORY_KEY = "openalex-local-search-history-v1";
const BASKET_KEY = "openalex-local-basket-v1";
const MAX_HISTORY = 20;
const MAX_BREADCRUMBS = 20;

const breadcrumbs = [];

export function getTheme() {
  try {
    const val = localStorage.getItem(THEME_KEY) || localStorage.getItem(LEGACY_ELH_THEME_KEY);
    return val === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function setTheme(theme) {
  const next = theme === "dark" ? "dark" : "light";
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.setAttribute("data-theme", next);
  }
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    // Ignore sandbox/private-mode errors
  }
  return next;
}

export function toggleTheme() {
  return setTheme(getTheme() === "dark" ? "light" : "dark");
}

export function pushBreadcrumb(entry) {
  if (!entry || !entry.id) return;
  const top = breadcrumbs[breadcrumbs.length - 1];
  if (top && top.entity === entry.entity && top.id === entry.id) return;
  breadcrumbs.push(entry);
  if (breadcrumbs.length > MAX_BREADCRUMBS) breadcrumbs.shift();
}

export function previousBreadcrumb() {
  return breadcrumbs.length >= 2 ? breadcrumbs[breadcrumbs.length - 2] : null;
}

export function popBreadcrumb() {
  if (breadcrumbs.length < 2) return null;
  breadcrumbs.pop();
  return breadcrumbs[breadcrumbs.length - 1] || null;
}

export function breadcrumbTrail() {
  return breadcrumbs.slice(-5);
}

export function clearBreadcrumbs() {
  breadcrumbs.length = 0;
}

function readStorage(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore quota/private-mode storage errors
  }
}

export function getSearchHistory() {
  const list = readStorage(HISTORY_KEY, []);
  return Array.isArray(list) ? list : [];
}

export function recordSearchHistory(entry) {
  if (!entry || !entry.label) return;
  const list = getSearchHistory().filter(item => item.search !== entry.search);
  list.unshift({ ...entry, time: Date.now() });
  writeStorage(HISTORY_KEY, list.slice(0, MAX_HISTORY));
}

export function clearSearchHistory() {
  writeStorage(HISTORY_KEY, []);
}

export function getBasket() {
  const raw = readStorage(BASKET_KEY, {});
  return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
}

export function basketSize() {
  return Object.keys(getBasket()).length;
}

export function isInBasket(id) {
  return Boolean(id && getBasket()[id]);
}

export function toggleBasketItem(record) {
  if (!record || !record.id) return false;
  const map = getBasket();
  if (map[record.id]) {
    delete map[record.id];
    writeStorage(BASKET_KEY, map);
    return false;
  }
  map[record.id] = {
    id: record.id,
    title: record.title || record.display_name || record.id,
    year: record.publication_year || (record.first_submitted || "").slice(0, 4) || "",
    doi: record.doi || "",
    source: record.source || "openalex",
    added: Date.now(),
  };
  writeStorage(BASKET_KEY, map);
  return true;
}

export function addManyToBasket(records) {
  const map = getBasket();
  let added = 0;
  for (const record of records || []) {
    if (!record || !record.id || map[record.id]) continue;
    map[record.id] = {
      id: record.id,
      title: record.title || record.display_name || record.id,
      year: record.publication_year || (record.first_submitted || "").slice(0, 4) || "",
      doi: record.doi || "",
      source: record.source || "openalex",
      added: Date.now(),
    };
    added++;
  }
  writeStorage(BASKET_KEY, map);
  return added;
}

export function removeFromBasket(id) {
  const map = getBasket();
  delete map[id];
  writeStorage(BASKET_KEY, map);
}

export function clearBasket() {
  writeStorage(BASKET_KEY, {});
}
