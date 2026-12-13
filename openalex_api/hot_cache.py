"""Bounded thread-safe in-process caches for immutable snapshot metadata and hot reads.

All cached entries are strictly keyed by workspace root and generation/release identity.
Setting `hot_cache_entries=0` / `hot_cache_meta_entries=0` or `manifest_cache_ttl=0`
disables the corresponding layer cleanly.
"""
from collections import OrderedDict
import copy
import threading
import time


class _BoundedLRU:
    def __init__(self, name: str):
        self.name = name
        self._lock = threading.Lock()
        self._data: OrderedDict = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key, capacity: int):
        if capacity <= 0:
            return False, None
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return True, self._data[key]
            self.misses += 1
            return False, None

    def put(self, key, value, capacity: int):
        if capacity <= 0:
            return
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > capacity:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0

    def stats(self) -> dict:
        with self._lock:
            total = self.hits + self.misses
            return {
                "hits": self.hits,
                "misses": self.misses,
                "entries": len(self._data),
                "hit_rate": round(self.hits / total, 4) if total else 0.0,
            }


_MANIFEST_LOCK = threading.Lock()
_MANIFEST_CACHE: dict = {}
_MANIFEST_HITS = 0
_MANIFEST_MISSES = 0

_DETAILS_LRU = _BoundedLRU("details")
_RESOLVE_LRU = _BoundedLRU("resolve")
_META_LRU = _BoundedLRU("meta")


def clear_manifests():
    global _MANIFEST_HITS, _MANIFEST_MISSES
    with _MANIFEST_LOCK:
        _MANIFEST_CACHE.clear()
        _MANIFEST_HITS = 0
        _MANIFEST_MISSES = 0


def clear():
    clear_manifests()
    _DETAILS_LRU.clear()
    _RESOLVE_LRU.clear()
    _META_LRU.clear()


def get_manifest(key, ttl: float, loader):
    """Short-TTL cache for generation/search/version manifest reads on shared storage."""
    global _MANIFEST_HITS, _MANIFEST_MISSES
    if ttl <= 0:
        return loader()
    now = time.monotonic()
    with _MANIFEST_LOCK:
        entry = _MANIFEST_CACHE.get(key)
        if entry is not None and now < entry[0]:
            _MANIFEST_HITS += 1
            return copy.deepcopy(entry[1])
        _MANIFEST_MISSES += 1
    value = loader()
    with _MANIFEST_LOCK:
        if len(_MANIFEST_CACHE) > 64:
            _MANIFEST_CACHE.clear()
        _MANIFEST_CACHE[key] = (time.monotonic() + ttl, copy.deepcopy(value))
    return value


def get_details(root: str, generation: str, entity: str, keys: list[str], capacity: int, loader) -> dict:
    """Partial-hit LRU cache for immutable entity detail JSON records."""
    if capacity <= 0 or not keys:
        return loader(keys)
    found = {}
    missing = []
    for k in keys:
        hit, val = _DETAILS_LRU.get((root, generation, entity, k), capacity)
        if hit:
            found[k] = dict(val)
        else:
            missing.append(k)
    if missing:
        loaded = loader(missing)
        for k, rec in loaded.items():
            _DETAILS_LRU.put((root, generation, entity, k), dict(rec), capacity)
            found[k] = dict(rec)
    return found


def get_resolve_many(
    root: str, generation: str, entity: str, scheme: str, values: list[str], capacity: int, loader
) -> dict[str, list[str]]:
    """Partial-hit LRU cache for identifier resolution mappings (DOI, ORCID, PMID, etc.)."""
    if capacity <= 0 or not values:
        return loader(values)
    out = {}
    missing = []
    for v in values:
        hit, mapped = _RESOLVE_LRU.get((root, generation, entity, scheme, v), capacity)
        if hit:
            if mapped:
                out[v] = list(mapped)
        else:
            missing.append(v)
    if missing:
        loaded = loader(missing)
        for v in missing:
            mapped = tuple(loaded.get(v) or ())
            _RESOLVE_LRU.put((root, generation, entity, scheme, v), mapped, capacity)
            if mapped:
                out[v] = list(mapped)
    return out


def get_meta(key, capacity: int, loader):
    """Bounded LRU cache for immutable version-group and citation-count payloads."""
    if capacity <= 0:
        return loader()
    hit, val = _META_LRU.get(key, capacity)
    if hit:
        return copy.deepcopy(val)
    val = loader()
    _META_LRU.put(key, copy.deepcopy(val), capacity)
    return val


def stats() -> dict:
    with _MANIFEST_LOCK:
        mtotal = _MANIFEST_HITS + _MANIFEST_MISSES
        mstats = {
            "hits": _MANIFEST_HITS,
            "misses": _MANIFEST_MISSES,
            "entries": len(_MANIFEST_CACHE),
            "hit_rate": round(_MANIFEST_HITS / mtotal, 4) if mtotal else 0.0,
        }
    return {
        "manifest": mstats,
        "details": _DETAILS_LRU.stats(),
        "resolve": _RESOLVE_LRU.stats(),
        "meta": _META_LRU.stats(),
    }
