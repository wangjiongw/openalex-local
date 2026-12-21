"""Permanent, compactable incremental Overlay store for local OpenAlex.

Keeps frozen snapshot databases (oa_full_*) and sealed Manticore segments
strictly untouched. All post-baseline updates and lithub enrichment sidecars
live in an independent ClickHouse database (default: oa_overlay) plus a
native_v2-compatible Manticore RT table (default: oa_overlay_works_rt) whose
document IDs live in the disjoint high-bit range [2^60, 2^61).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import math
import re
import threading
import time
from pathlib import Path
from typing import Any

import orjson

from . import arxiv_source, config as _config_mod, hot_cache, manticore_engine, manticore_formats, model
from .backend import Backend, BackendError, database, sql_list, sql_string
from .config import ROOT, atomic_json, cached_config, config
from .manticore_engine import checked_name

LOG = logging.getLogger(__name__)

OVERLAY_DOCID_BIT = 1 << 60
OVERLAY_DOCID_MASK = (1 << 56) - 1
OVERLAY_STATE_FILE = "overlay-active.json"
MAX_ALIAS_HOPS = 4

_SEQ_LOCK = threading.Lock()
_LAST_SEQ = 0

_TYPE_MAP = {
    "journal-article": "article",
    "proceedings-article": "article",
    "posted-content": "preprint",
    "book-chapter": "book-chapter",
    "monograph": "book",
    "reference-entry": "reference-entry",
    "dataset": "dataset",
    "review-article": "review",
}


def next_seq() -> int:
    """Return a strictly monotonic uint64 sequence number for ReplacingMergeTree."""
    global _LAST_SEQ
    with _SEQ_LOCK:
        now = time.time_ns()
        if now <= _LAST_SEQ:
            now = _LAST_SEQ + 1
        _LAST_SEQ = now
        return now


def checked_db_name(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value):
        raise ValueError("invalid ClickHouse overlay database name")
    return value


def overlay_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read overlay settings supporting both nested cfg['overlay'] and flat keys."""
    if cfg is None:
        c = config() if config is not _config_mod.config else cached_config()
    else:
        c = cfg
    nested = c.get("overlay") if isinstance(c.get("overlay"), dict) else {}
    enabled = nested["enabled"] if "enabled" in nested else c.get("overlay_enabled", False)
    keys = nested["ingest_api_keys"] if "ingest_api_keys" in nested else c.get("overlay_ingest_api_keys", [])
    roots = nested["allowed_handoff_roots"] if "allowed_handoff_roots" in nested else c.get("overlay_allowed_handoff_roots", [])
    db_name = nested["database"] if "database" in nested else c.get("overlay_database", "oa_overlay")
    mc_table = nested["manticore_table"] if "manticore_table" in nested else c.get("overlay_manticore_table", "oa_overlay_works_rt")
    return {
        "enabled": bool(enabled),
        "ingest_api_keys": [str(k) for k in (keys or []) if isinstance(k, str) and k.strip()],
        "allowed_handoff_roots": [str(r) for r in (roots or []) if isinstance(r, str) and r.strip()],
        "database": checked_db_name(str(db_name or "oa_overlay")),
        "manticore_table": checked_name(str(mc_table or "oa_overlay_works_rt")),
    }


def overlay_manticore_docid(work_id: str) -> int:
    """Deterministic positive signed 64-bit Manticore docid in [2^60, 2^61)."""
    if not isinstance(work_id, str) or not work_id.strip():
        raise ValueError("work_id must be a non-empty string")
    digest = hashlib.blake2b(work_id.strip().encode("utf-8"), digest_size=8).digest()
    low56 = int.from_bytes(digest, "big") & OVERLAY_DOCID_MASK
    if low56 == 0:
        low56 = 1
    return OVERLAY_DOCID_BIT | low56


def is_overlay_docid(docid: int | str) -> bool:
    try:
        return int(docid) >= OVERLAY_DOCID_BIT
    except (TypeError, ValueError):
        return False


def normalize_arxiv_id(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    m = re.match(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.48550/arxiv\.(.+)$", s, re.I)
    if m:
        s = m.group(1)
    try:
        return arxiv_source.identifier(s).lower()
    except ValueError:
        return None


def _normalize_work_id_candidate(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.startswith("oa:"):
        s = s[3:]
    s = re.sub(r"^https?://(?:api\.)?openalex\.org/", "", s, flags=re.I)
    if re.fullmatch(r"W[1-9]\d*", s, re.I):
        return s.upper()
    if s.startswith("OVL:doi:"):
        d = model.doi(s[8:])
        return f"OVL:doi:{d}" if d else None
    if s.startswith("OVL:arxiv:"):
        a = normalize_arxiv_id(s[10:])
        return f"OVL:arxiv:{a}" if a else None
    return None


def _normalize_orcid(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    tail = value.strip().rstrip("/").split("/")[-1]
    if re.fullmatch(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx]", tail):
        return "https://orcid.org/" + tail.upper()
    return None


def _normalize_date(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        datetime.date.fromisoformat(s)
        return s
    except ValueError:
        return None


def _safe_int(value: Any, *, minimum: int | None = None, maximum: int | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    if minimum is not None and n < minimum:
        return None
    if maximum is not None and n > maximum:
        return None
    return n


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def text_to_inverted_index(text: Any) -> dict[str, list[int]] | None:
    """Convert plain abstract text into OpenAlex abstract_inverted_index without altering wording."""
    if not isinstance(text, str):
        return None
    words = text.split()
    if not words:
        return None
    inv: dict[str, list[int]] = {}
    for idx, w in enumerate(words):
        inv.setdefault(w, []).append(idx)
    return inv


def _normalize_topic(topic: Any) -> dict[str, Any] | None:
    if not isinstance(topic, dict):
        return None
    out: dict[str, Any] = {}
    tid = topic.get("id")
    if tid:
        cid = model.canonical_id(str(tid))
        if re.fullmatch(r"T[1-9]\d*", cid):
            out["id"] = "https://openalex.org/" + cid
    if topic.get("display_name"):
        out["display_name"] = str(topic["display_name"])
    for level, plural in (("domain", "domains"), ("field", "fields"), ("subfield", "subfields")):
        sub = topic.get(level)
        if isinstance(sub, dict) and sub.get("id"):
            out[level] = sub
        else:
            raw_id = topic.get(level + "_id")
            if raw_id is not None and str(raw_id).strip():
                sv = str(raw_id).strip()
                if sv.isdigit():
                    out[level] = {"id": f"https://openalex.org/{plural}/{sv}"}
                elif sv.startswith("https://openalex.org/"):
                    out[level] = {"id": sv}
    return out or None


def _normalize_source_dict(
    source_id: Any = None,
    venue: Any = None,
    issn_l: Any = None,
    issns: Any = None,
    publisher: Any = None,
) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    if source_id:
        cid = model.canonical_id(str(source_id))
        if re.fullmatch(r"S[1-9]\d*", cid):
            out["id"] = "https://openalex.org/" + cid
    if venue and isinstance(venue, str) and venue.strip():
        out["display_name"] = venue.strip()
    if issn_l and isinstance(issn_l, str) and issn_l.strip():
        out["issn_l"] = issn_l.strip()
    if isinstance(issns, list):
        cleaned = [str(x).strip() for x in issns if isinstance(x, str) and x.strip()]
        if cleaned:
            out["issn"] = cleaned
    if publisher and isinstance(publisher, str) and publisher.strip():
        out["host_organization_name"] = publisher.strip()
    return out or None


def _extract_pmid_pmcid(record: dict[str, Any]) -> tuple[str | None, str | None]:
    ids_obj = record.get("ids") if isinstance(record.get("ids"), dict) else {}
    pmid_raw = record.get("pmid") or ids_obj.get("pmid")
    pmcid_raw = record.get("pmcid") or ids_obj.get("pmcid")
    pmid = None
    if pmid_raw:
        tail = str(pmid_raw).strip().rstrip("/").split("/")[-1]
        if tail.isdigit():
            pmid = tail
    pmcid = None
    if pmcid_raw:
        tail = str(pmcid_raw).strip().rstrip("/").split("/")[-1].upper()
        if re.fullmatch(r"PMC\d+", tail):
            pmcid = tail
    return pmid, pmcid


def _build_identifiers(
    work_id: str,
    norm_doi: str | None,
    norm_arxiv: str | None,
    pmid: str | None,
    pmcid: str | None,
) -> list[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    if work_id.startswith("W"):
        out.add(("openalex", work_id))
    if norm_doi:
        out.add(("doi", norm_doi))
    if norm_arxiv:
        out.add(("arxiv", norm_arxiv))
    if pmid:
        out.add(("pmid", pmid))
    if pmcid:
        out.add(("pmcid", pmcid.lower()))
    return sorted(out)


def normalize_incoming_record(
    record: dict[str, Any], default_source: str = "unknown"
) -> dict[str, Any] | None:
    """Normalize any of the 5 lithub meta_delta formats or native OpenAlex Work JSON.

    Returns None when the record has neither a valid OpenAlex W-ID, DOI, nor arXiv ID.
    Never fabricates abstracts, references, or OpenAlex W IDs.
    """
    if not isinstance(record, dict):
        return None
    source = str(record.get("raw_source") or default_source or "unknown").strip() or "unknown"
    ids_obj = record.get("ids") if isinstance(record.get("ids"), dict) else {}

    norm_doi = model.doi(record.get("doi")) or model.doi(ids_obj.get("doi"))
    norm_arxiv = (
        normalize_arxiv_id(record.get("arxiv_id"))
        or normalize_arxiv_id(ids_obj.get("arxiv"))
        or (normalize_arxiv_id(record.get("id")) if isinstance(record.get("id"), str) and "arxiv" in record.get("id", "").lower() else None)
        or (normalize_arxiv_id(norm_doi) if norm_doi and norm_doi.startswith("10.48550/arxiv.") else None)
    )
    pmid, pmcid = _extract_pmid_pmcid(record)

    work_id = (
        _normalize_work_id_candidate(record.get("openalex_id"))
        or _normalize_work_id_candidate(ids_obj.get("openalex"))
        or _normalize_work_id_candidate(record.get("id"))
    )
    if work_id is None:
        if norm_doi:
            work_id = f"OVL:doi:{norm_doi}"
        elif norm_arxiv:
            work_id = f"OVL:arxiv:{norm_arxiv}"
        else:
            return None

    is_native_oa = (
        isinstance(record.get("id"), str)
        and (
            record["id"].startswith("https://openalex.org/W")
            or bool(re.fullmatch(r"W[1-9]\d*", record["id"]))
        )
        and (
            "authorships" in record
            or "abstract_inverted_index" in record
            or "primary_location" in record
        )
    )

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if is_native_oa:
        raw = dict(record)
        raw["id"] = "https://openalex.org/" + work_id if work_id.startswith("W") else work_id
        raw_ids = dict(ids_obj)
        if work_id.startswith("W"):
            raw_ids.setdefault("openalex", "https://openalex.org/" + work_id)
        if norm_doi:
            raw["doi"] = "https://doi.org/" + norm_doi
            raw_ids["doi"] = "https://doi.org/" + norm_doi
        if norm_arxiv:
            raw_ids["arxiv"] = norm_arxiv
        if pmid:
            raw_ids.setdefault("pmid", "https://pubmed.ncbi.nlm.nih.gov/" + pmid)
        if pmcid:
            raw_ids.setdefault("pmcid", "https://www.ncbi.nlm.nih.gov/pmc/articles/" + pmcid)
        raw["ids"] = raw_ids
        if not raw.get("abstract_inverted_index") and isinstance(raw.get("abstract"), str):
            inv = text_to_inverted_index(raw.get("abstract"))
            if inv:
                raw["abstract_inverted_index"] = inv
        pub_year = _safe_int(raw.get("publication_year"), minimum=1000, maximum=2999)
        if pub_year is None:
            pdate = _normalize_date(raw.get("publication_date"))
            if pdate:
                pub_year = int(pdate[:4])
        updated_at = str(raw.get("updated_date") or now_iso)
    else:
        title = str(record.get("title") or record.get("display_name") or "").strip() or None
        pub_date = (
            _normalize_date(record.get("publication_date"))
            or _normalize_date(record.get("pub_date"))
            or _normalize_date(record.get("datestamp"))
        )
        pub_year = (
            _safe_int(record.get("publication_year"), minimum=1000, maximum=2999)
            or _safe_int(record.get("pub_year"), minimum=1000, maximum=2999)
            or _safe_int(record.get("first_year"), minimum=1000, maximum=2999)
            or (int(pub_date[:4]) if pub_date else None)
        )
        raw_type = str(record.get("type") or "").strip().lower()
        if not raw_type and norm_arxiv and not norm_doi:
            raw_type = "preprint"
        work_type = _TYPE_MAP.get(raw_type, raw_type or ("preprint" if source in ("arxiv_oai", "hf_daily_papers", "eartharxiv_osf") else "article"))

        # Authors -> OpenAlex authorships
        authorships: list[dict[str, Any]] = []
        raw_authors = record.get("authorships")
        if isinstance(raw_authors, list) and raw_authors and isinstance(raw_authors[0], dict) and "author" in raw_authors[0]:
            authorships = raw_authors
        else:
            author_items = record.get("authors") or []
            if isinstance(author_items, str):
                author_items = [{"name": a.strip()} for a in author_items.split(",") if a.strip()]
            n_auth = len(author_items)
            for idx, item in enumerate(author_items):
                if isinstance(item, str):
                    name, orcid = item.strip(), None
                elif isinstance(item, dict):
                    name = str(item.get("name") or item.get("display_name") or "").strip()
                    orcid = _normalize_orcid(item.get("orcid"))
                else:
                    continue
                if not name:
                    continue
                pos = "first" if idx == 0 else ("last" if idx == n_auth - 1 else "middle")
                authorships.append(
                    {
                        "author_position": pos,
                        "author": {"id": None, "display_name": name, "orcid": orcid},
                        "raw_author_name": name,
                        "institutions": [],
                        "countries": [],
                        "is_corresponding": False,
                    }
                )

        # Abstract -> abstract_inverted_index (never fabricate)
        abs_inv = record.get("abstract_inverted_index")
        if not isinstance(abs_inv, dict):
            abs_inv = text_to_inverted_index(record.get("abstract"))

        # Locations & OA
        landing = record.get("landing_page_url")
        if not landing and norm_arxiv and source in ("arxiv_oai", "hf_daily_papers"):
            landing = f"https://arxiv.org/abs/{norm_arxiv}"
        elif not landing and norm_doi:
            landing = f"https://doi.org/{norm_doi}"

        pdf_url = record.get("oa_pdf_url")
        if not pdf_url and isinstance(record.get("pdf_links"), list) and record["pdf_links"]:
            pdf_url = record["pdf_links"][0]
        if not pdf_url and norm_arxiv and source in ("arxiv_oai", "hf_daily_papers"):
            pdf_url = f"https://arxiv.org/pdf/{norm_arxiv}.pdf"

        license_val = record.get("license")
        if isinstance(license_val, str):
            license_val = license_val.strip() or None
        else:
            license_val = None

        is_oa_raw = record.get("is_oa")
        if isinstance(is_oa_raw, bool):
            is_oa = is_oa_raw
        else:
            is_oa = bool(pdf_url) or source in ("arxiv_oai", "hf_daily_papers", "eartharxiv_osf")

        venue_name = record.get("venue")
        if not venue_name and source == "arxiv_oai":
            venue_name = "arXiv"
        src_obj = _normalize_source_dict(
            source_id=record.get("source_id"),
            venue=venue_name,
            issn_l=record.get("venue_issn_l"),
            issns=record.get("venue_issns"),
            publisher=record.get("publisher"),
        )
        version_str = "submittedVersion" if work_type == "preprint" else "publishedVersion"
        primary_location = {
            "is_oa": is_oa,
            "landing_page_url": landing,
            "pdf_url": pdf_url,
            "source": src_obj,
            "license": license_val,
            "version": version_str,
            "is_accepted": version_str != "submittedVersion",
            "is_published": version_str == "publishedVersion",
        }
        locations = [primary_location] if (landing or pdf_url or src_obj) else []
        best_oa = primary_location if is_oa and (pdf_url or landing) else None
        oa_status = "green" if (is_oa and work_type == "preprint") else ("gold" if is_oa else "closed")

        # Topics & keywords
        ptopic = _normalize_topic(record.get("primary_topic"))
        topics: list[dict[str, Any]] = []
        if ptopic:
            topics.append(ptopic)
        for extra_t in record.get("topics") or []:
            nt = _normalize_topic(extra_t)
            if nt and nt not in topics:
                topics.append(nt)

        kw_names: list[str] = []
        for field_key in ("tags", "categories", "hf_ai_keywords", "domain_tags"):
            vals = record.get(field_key)
            if isinstance(vals, list):
                for item in vals:
                    s_val = str(item).strip()
                    if s_val and s_val not in kw_names:
                        kw_names.append(s_val)
        keywords = [{"display_name": k} for k in kw_names]

        raw_ids = {}
        if work_id.startswith("W"):
            raw_ids["openalex"] = "https://openalex.org/" + work_id
        else:
            raw_ids["openalex"] = work_id
        if norm_doi:
            raw_ids["doi"] = "https://doi.org/" + norm_doi
        if norm_arxiv:
            raw_ids["arxiv"] = norm_arxiv
        if pmid:
            raw_ids["pmid"] = "https://pubmed.ncbi.nlm.nih.gov/" + pmid
        if pmcid:
            raw_ids["pmcid"] = "https://www.ncbi.nlm.nih.gov/pmc/articles/" + pmcid

        cited_by = _safe_int(
            record.get("cited_by_count") if record.get("cited_by_count") is not None else record.get("is_referenced_by_count"),
            minimum=0,
        )
        updated_at = str(record.get("updated_date") or record.get("datestamp") or pub_date or now_iso)
        created_at = str(record.get("created_date") or pub_date or now_iso)

        raw = {
            "id": "https://openalex.org/" + work_id if work_id.startswith("W") else work_id,
            "doi": ("https://doi.org/" + norm_doi) if norm_doi else None,
            "title": title,
            "display_name": title,
            "publication_year": pub_year,
            "publication_date": pub_date,
            "ids": raw_ids,
            "language": record.get("language"),
            "type": work_type,
            "type_crossref": record.get("type") if source == "crossref_api" else None,
            "is_retracted": bool(record.get("is_retracted", False)),
            "is_paratext": work_type == "paratext",
            "has_fulltext": bool(pdf_url),
            "cited_by_count": cited_by if cited_by is not None else 0,
            "fwci": _safe_float(record.get("fwci")),
            "open_access": {
                "is_oa": is_oa,
                "oa_status": oa_status,
                "oa_url": pdf_url or (landing if is_oa else None),
                "any_repository_has_fulltext": bool(norm_arxiv or source == "eartharxiv_osf"),
            },
            "authorships": authorships,
            "primary_location": primary_location if locations else None,
            "best_oa_location": best_oa,
            "locations": locations,
            "locations_count": len(locations),
            "primary_topic": ptopic,
            "topics": topics,
            "keywords": keywords,
            "concepts": [],
            "referenced_works": list(record.get("referenced_works") or []),
            "related_works": list(record.get("related_works") or []),
            "abstract_inverted_index": abs_inv,
            "created_date": created_at[:10] if len(created_at) >= 10 else created_at,
            "updated_date": updated_at,
        }

    return {
        "work_id": work_id,
        "canonical_key": work_id,
        "manticore_docid": overlay_manticore_docid(work_id),
        "source": source,
        "publication_year": pub_year or 0,
        "doi": norm_doi or "",
        "arxiv_id": norm_arxiv or "",
        "pmid": pmid or "",
        "pmcid": pmcid or "",
        "updated_at": updated_at,
        "raw": raw,
        "identifiers": _build_identifiers(work_id, norm_doi, norm_arxiv, pmid, pmcid),
    }


def merge_work_records(primary: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    """Keep authoritative fields from primary and fill missing metadata from fallback."""
    merged = dict(primary)
    for field in (
        "title",
        "display_name",
        "doi",
        "publication_year",
        "publication_date",
        "language",
        "abstract_inverted_index",
        "primary_location",
        "best_oa_location",
        "primary_topic",
        "fwci",
    ):
        if not merged.get(field) and fallback.get(field):
            merged[field] = fallback[field]
    for list_field in ("authorships", "locations", "topics", "keywords", "referenced_works", "related_works"):
        if not merged.get(list_field) and fallback.get(list_field):
            merged[list_field] = fallback[list_field]
    if (merged.get("cited_by_count") or 0) == 0 and (fallback.get("cited_by_count") or 0) > 0:
        merged["cited_by_count"] = fallback["cited_by_count"]
    p_ids = dict(merged.get("ids") or {})
    for k, v in (fallback.get("ids") or {}).items():
        if k == "openalex":
            continue
        if v and not p_ids.get(k):
            p_ids[k] = v
    merged["ids"] = p_ids
    p_oa = dict(merged.get("open_access") or {})
    f_oa = fallback.get("open_access") or {}
    if not p_oa.get("is_oa") and f_oa.get("is_oa"):
        merged["open_access"] = f_oa
    elif not p_oa.get("oa_url") and f_oa.get("oa_url"):
        p_oa["oa_url"] = f_oa["oa_url"]
        merged["open_access"] = p_oa
    if merged.get("locations"):
        merged["locations_count"] = len(merged["locations"])
    return merged


def ensure_schema(b: Backend, db_name: str | None = None) -> str:
    """Idempotently create the independent oa_overlay database and tables."""
    db = checked_db_name(db_name or overlay_config()["database"])
    b.ch(f"CREATE DATABASE IF NOT EXISTS {db}")
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_works (
          canonical_key String,
          work_id String,
          manticore_docid UInt64,
          source LowCardinality(String),
          publication_year Int32,
          doi String,
          arxiv_id String,
          updated_at String,
          updated_seq UInt64,
          deleted UInt8,
          raw String CODEC(ZSTD(6))
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (work_id)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_identifiers (
          scheme LowCardinality(String),
          value String,
          work_id String,
          updated_seq UInt64,
          deleted UInt8
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (scheme, value, work_id)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_id_aliases (
          old_id String,
          target_id String,
          reason String,
          updated_seq UInt64
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (old_id)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_lithub_enrichment (
          lookup_key String,
          doc_id String,
          openalex_id String,
          doi String,
          arxiv_id String,
          payload String CODEC(ZSTD(6)),
          updated_seq UInt64
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (lookup_key)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_suppressed_base_ids (
          base_numeric_id UInt64,
          work_id String,
          reason String,
          updated_seq UInt64
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (base_numeric_id)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_batches (
          job_id String,
          idempotency_key String,
          batch_kind LowCardinality(String),
          source LowCardinality(String),
          manifest_sha256 String,
          status LowCardinality(String),
          inserted UInt64,
          updated UInt64,
          promoted UInt64,
          suppressed_base UInt64,
          enrichments_upserted UInt64,
          skipped_invalid UInt64,
          committed_at String
        ) ENGINE=MergeTree()
        ORDER BY (committed_at, job_id)"""
    )
    b.ch(
        f"""CREATE TABLE IF NOT EXISTS {db}.overlay_watermarks (
          source LowCardinality(String),
          latest_batch_id String,
          latest_record_date String,
          record_count UInt64,
          updated_at String,
          updated_seq UInt64
        ) ENGINE=ReplacingMergeTree(updated_seq)
        ORDER BY (source)"""
    )
    return db


def ensure_manticore_table(
    mc_client: Any,
    table_name: str | None = None,
    layout: str = "native_v2",
) -> str:
    """Idempotently create the Manticore RT table matching the active search layout."""
    table = checked_name(table_name or overlay_config()["manticore_table"])
    existing = {row.get("Index") or row.get("Table") for row in mc_client.rows("SHOW TABLES")}
    if table not in existing:
        if layout == "native_v2":
            manticore_formats.create(mc_client, table)
        else:
            manticore_engine.create(mc_client, table)
    return table


def manticore_delete_ids(mc_client: Any, table: str, doc_ids: list[int]) -> Any:
    """Delete Manticore RT docids via /bulk without modifying manticore_engine.py."""
    checked_name(table)
    ids = [int(i) for i in doc_ids if int(i) > 0]
    if not ids:
        return None
    if hasattr(mc_client, "delete_ids"):
        return mc_client.delete_ids(table, ids)
    payload = b"".join(orjson.dumps({"delete": {"index": table, "id": i}}) + b"\n" for i in ids)
    r = mc_client.http.post("/bulk", content=payload, headers={"Content-Type": "application/x-ndjson"})
    r.raise_for_status()
    data = r.json()
    if data.get("errors") or data.get("error"):
        raise BackendError("Manticore bulk delete failed: " + str(data)[:1200])
    return data


def project_overlay_for_manticore(
    work_id: str,
    manticore_docid: int,
    raw_record: dict[str, Any],
    layout: str = "native_v2",
    source_version: int = 1,
    source: str = "overlay",
) -> tuple[int, dict[str, Any]]:
    """Project an Overlay work into the exact Manticore schema using high-bit docid.

    Preserves manticore_engine.py and manticore_formats.py byte-for-byte for
    projection-compatibility.json verification.
    """
    from .semantics import digest as record_digest

    reasons = ("overlay:" + str(source or "unknown"),)
    is_numeric_work = bool(re.fullmatch(r"W[1-9]\d*", work_id))
    proj_record = raw_record if is_numeric_work else dict(raw_record, id="https://openalex.org/W1")
    row = {
        "raw": orjson.dumps(proj_record).decode("utf-8"),
        "version": int(source_version),
    }
    if layout == "native_v2":
        _, doc = manticore_formats.project_native("works", row, group="overlay", reasons=reasons)
    else:
        _, doc = manticore_engine.project("works", row, group="overlay", reasons=reasons)
    if not is_numeric_work:
        doc["original_id"] = work_id
        doc["source_hash"] = record_digest(raw_record)
        doc["attrs"]["id"] = work_id
        doc.pop("projection_hash", None)
        doc["projection_hash"] = hashlib.sha256(orjson.dumps(doc, option=orjson.OPT_SORT_KEYS)).hexdigest()
    return int(manticore_docid), doc


def _insert_overlay_rows(b: Backend, db: str, table: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    data = b"".join(orjson.dumps(r) + b"\n" for r in rows)
    b.ch(f"INSERT INTO {db}.{table} FORMAT JSONEachRow", data)


def _active_base_generation() -> str | None:
    try:
        p = _config_mod.ROOT / "var/active.json"
        if p.exists():
            return json.loads(p.read_text()).get("generation")
    except (OSError, ValueError):
        pass
    return None


def _base_works_existing(b: Backend, base_generation: str | None, work_ids: list[str]) -> set[str]:
    if not base_generation or not work_ids:
        return set()
    wids = sorted({w for w in work_ids if re.fullmatch(r"W[1-9]\d*", w)})
    if not wids:
        return set()
    try:
        db = database(base_generation)
        rows = b.ch(
            f"SELECT DISTINCT id FROM {db}.entities WHERE entity='works' AND id IN {sql_list(wids)} FORMAT JSONEachRow"
        )
        return {r["id"] for r in rows}
    except Exception:
        return set()


def _base_resolve_unique_dois(b: Backend, base_generation: str | None, dois: list[str]) -> dict[str, str]:
    """Return doi -> unique W-ID only when the frozen base maps that DOI unambiguously."""
    if not base_generation or not dois:
        return {}
    clean = sorted({d for d in dois if d})
    if not clean:
        return {}
    try:
        mapping = b.resolve_many(base_generation, "works", "doi", clean)
    except Exception:
        return {}
    unique: dict[str, str] = {}
    for d, candidates in mapping.items():
        w_only = [c for c in candidates if re.fullmatch(r"W[1-9]\d*", c)]
        if len(w_only) == 1:
            unique[d] = w_only[0]
    return unique


def _query_overlay_identifiers_raw(
    b: Backend, db: str, scheme: str, values: list[str]
) -> dict[str, list[str]]:
    clean = sorted({v for v in values if v})
    if not clean:
        return {}
    rows = b.ch(
        f"SELECT value, work_id FROM {db}.overlay_identifiers FINAL "
        f"WHERE scheme={sql_string(scheme)} AND value IN {sql_list(clean)} AND deleted=0 "
        "ORDER BY value, work_id FORMAT JSONEachRow"
    )
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(r["value"], []).append(r["work_id"])
    return out


def _query_overlay_works_raw(b: Backend, db: str, work_ids: list[str]) -> dict[str, dict[str, Any]]:
    clean = sorted({w for w in work_ids if w})
    if not clean:
        return {}
    rows = b.ch(
        f"SELECT work_id, manticore_docid, source, publication_year, doi, arxiv_id, updated_at, raw "
        f"FROM {db}.overlay_works FINAL WHERE work_id IN {sql_list(clean)} AND deleted=0 FORMAT JSONEachRow"
    )
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        r_copy = dict(r)
        r_copy["raw_dict"] = orjson.loads(r["raw"])
        out[r["work_id"]] = r_copy
    return out


def _query_identifiers_for_work(b: Backend, db: str, work_ids: list[str]) -> list[tuple[str, str, str]]:
    clean = sorted({w for w in work_ids if w})
    if not clean:
        return []
    rows = b.ch(
        f"SELECT scheme, value, work_id FROM {db}.overlay_identifiers FINAL "
        f"WHERE work_id IN {sql_list(clean)} AND deleted=0 FORMAT JSONEachRow"
    )
    return [(r["scheme"], r["value"], r["work_id"]) for r in rows]


def ingest_meta_delta_records(
    b: Backend,
    mc_client: Any | None,
    records: list[dict[str, Any]],
    *,
    source: str = "unknown",
    batch_id: str = "",
    base_generation: str | None = None,
    layout: str = "native_v2",
    db_name: str | None = None,
    mc_table: str | None = None,
    batch_chunk: int = 500,
) -> dict[str, Any]:
    """Normalize, reconcile (including OVL->W promotion & base suppression), and commit meta_delta records."""
    db = ensure_schema(b, db_name)
    table = ensure_manticore_table(mc_client, mc_table, layout=layout) if mc_client is not None else None
    base_gen = base_generation if base_generation is not None else _active_base_generation()

    stats = {
        "inserted": 0,
        "updated": 0,
        "promoted": 0,
        "suppressed_base": 0,
        "skipped_invalid": 0,
        "latest_record_date": "",
    }

    for start in range(0, len(records), max(1, int(batch_chunk))):
        chunk = records[start : start + max(1, int(batch_chunk))]
        normalized: list[dict[str, Any]] = []
        for rec in chunk:
            item = normalize_incoming_record(rec, default_source=source)
            if item is None:
                stats["skipped_invalid"] += 1
                continue
            normalized.append(item)
            rec_date = (item["raw"].get("publication_date") or item.get("updated_at") or "")[:10]
            if rec_date and rec_date > stats["latest_record_date"]:
                stats["latest_record_date"] = rec_date

        if not normalized:
            continue

        # Preload existing overlay mappings by DOI and arXiv ID
        chunk_dois = [it["doi"] for it in normalized if it["doi"]]
        chunk_arxivs = [it["arxiv_id"] for it in normalized if it["arxiv_id"]]
        ovl_by_doi = _query_overlay_identifiers_raw(b, db, "doi", chunk_dois)
        ovl_by_arxiv = _query_overlay_identifiers_raw(b, db, "arxiv", chunk_arxivs)

        # Resolve DOIs of OVL-only incoming items against frozen base (unambiguous single match only)
        ovl_only_dois = [it["doi"] for it in normalized if it["doi"] and not it["work_id"].startswith("W")]
        base_doi_map = _base_resolve_unique_dois(b, base_gen, ovl_only_dois)

        # Collect all candidate existing overlay work_ids to load for merge / promotion
        candidate_existing_ids: set[str] = set()
        for it in normalized:
            candidate_existing_ids.add(it["work_id"])
            if it["doi"]:
                candidate_existing_ids.update(ovl_by_doi.get(it["doi"], []))
                if it["doi"] in base_doi_map:
                    candidate_existing_ids.add(base_doi_map[it["doi"]])
            if it["arxiv_id"]:
                candidate_existing_ids.update(ovl_by_arxiv.get(it["arxiv_id"], []))
        existing_works = _query_overlay_works_raw(b, db, list(candidate_existing_ids))

        # Track in-chunk resolved state so multiple records for the same paper merge cleanly
        pending_works: dict[str, dict[str, Any]] = {}
        tombstone_work_ids: dict[str, tuple[str, str]] = {}  # old_id -> (target_id, reason)
        mc_delete_docids: set[int] = set()
        alias_rows: list[dict[str, Any]] = []
        suppressed_rows: list[dict[str, Any]] = []

        # Helper indexes reflecting both DB state and current chunk updates
        live_doi_to_wid: dict[str, list[str]] = {k: list(v) for k, v in ovl_by_doi.items()}
        live_arxiv_to_wid: dict[str, list[str]] = {k: list(v) for k, v in ovl_by_arxiv.items()}

        for it in normalized:
            wid = it["work_id"]
            d_val = it["doi"]
            a_val = it["arxiv_id"]

            # 1) If incoming lacks a W-ID, check if an existing W-ID already exists in overlay or base
            if not wid.startswith("W"):
                existing_w: str | None = None
                for cand in (live_doi_to_wid.get(d_val, []) if d_val else []) + (
                    live_arxiv_to_wid.get(a_val, []) if a_val else []
                ):
                    if cand.startswith("W"):
                        existing_w = cand
                        break
                if existing_w is None and d_val and d_val in base_doi_map:
                    existing_w = base_doi_map[d_val]
                if existing_w is not None:
                    old_temp = wid
                    wid = existing_w
                    it["work_id"] = wid
                    it["canonical_key"] = wid
                    it["manticore_docid"] = overlay_manticore_docid(wid)
                    it["raw"]["id"] = "https://openalex.org/" + wid
                    it["raw"].setdefault("ids", {})["openalex"] = "https://openalex.org/" + wid
                    if old_temp != wid and old_temp in existing_works:
                        tombstone_work_ids[old_temp] = (wid, "linked_to_openalex")
                        mc_delete_docids.add(int(existing_works[old_temp]["manticore_docid"]))
                elif wid.startswith("OVL:arxiv:") and d_val:
                    # Prefer OVL:doi over OVL:arxiv when DOI is present
                    doi_wid = f"OVL:doi:{d_val}"
                    if wid in existing_works:
                        tombstone_work_ids[wid] = (doi_wid, "promoted_to_doi")
                        mc_delete_docids.add(int(existing_works[wid]["manticore_docid"]))
                    wid = doi_wid
                    it["work_id"] = wid
                    it["canonical_key"] = wid
                    it["manticore_docid"] = overlay_manticore_docid(wid)
                    it["raw"]["id"] = wid
                    it["raw"].setdefault("ids", {})["openalex"] = wid

            # 2) If incoming has a real W-ID (or OVL:doi), check for any OVL temp records to promote
            promoted_from: list[str] = []
            if wid.startswith("W"):
                for cand in (live_doi_to_wid.get(d_val, []) if d_val else []) + (
                    live_arxiv_to_wid.get(a_val, []) if a_val else []
                ):
                    if cand.startswith("OVL:") and cand != wid and cand not in promoted_from:
                        promoted_from.append(cand)
            elif wid.startswith("OVL:doi:") and a_val:
                for cand in live_arxiv_to_wid.get(a_val, []):
                    if cand.startswith("OVL:arxiv:") and cand != wid and cand not in promoted_from:
                        promoted_from.append(cand)

            for old_id in promoted_from:
                old_rec = pending_works.pop(old_id, None)
                old_raw = old_rec["raw"] if old_rec else (existing_works[old_id]["raw_dict"] if old_id in existing_works else None)
                if old_raw:
                    it["raw"] = merge_work_records(it["raw"], old_raw)
                tombstone_work_ids[old_id] = (wid, "promoted_to_openalex" if wid.startswith("W") else "promoted_to_doi")
                old_docid = (
                    int(existing_works[old_id]["manticore_docid"])
                    if old_id in existing_works
                    else overlay_manticore_docid(old_id)
                )
                mc_delete_docids.add(old_docid)
                stats["promoted"] += 1

            # 3) Merge with existing record for the same work_id (in-chunk or already in DB)
            prev = pending_works.get(wid)
            existed_in_db = wid in existing_works
            if prev is not None:
                it["raw"] = merge_work_records(it["raw"], prev["raw"])
                # Preserve combined identifiers
                if not it["doi"] and prev["doi"]:
                    it["doi"] = prev["doi"]
                if not it["arxiv_id"] and prev["arxiv_id"]:
                    it["arxiv_id"] = prev["arxiv_id"]
                if not it["pmid"] and prev["pmid"]:
                    it["pmid"] = prev["pmid"]
                if not it["pmcid"] and prev["pmcid"]:
                    it["pmcid"] = prev["pmcid"]
            elif existed_in_db:
                it["raw"] = merge_work_records(it["raw"], existing_works[wid]["raw_dict"])
                if not it["doi"] and existing_works[wid].get("doi"):
                    it["doi"] = existing_works[wid]["doi"]
                if not it["arxiv_id"] and existing_works[wid].get("arxiv_id"):
                    it["arxiv_id"] = existing_works[wid]["arxiv_id"]
                stats["updated"] += 1
            else:
                stats["inserted"] += 1

            # Refresh identifiers & scalar fields after merges
            it["identifiers"] = _build_identifiers(
                wid,
                it["doi"] or None,
                it["arxiv_id"] or None,
                it["pmid"] or None,
                it["pmcid"] or None,
            )
            it["publication_year"] = _safe_int(it["raw"].get("publication_year"), minimum=1000, maximum=2999) or 0
            pending_works[wid] = it

            if it["doi"]:
                lst = live_doi_to_wid.setdefault(it["doi"], [])
                if wid not in lst:
                    lst.append(wid)
                for old_id in promoted_from:
                    if old_id in lst:
                        lst.remove(old_id)
            if it["arxiv_id"]:
                lst = live_arxiv_to_wid.setdefault(it["arxiv_id"], [])
                if wid not in lst:
                    lst.append(wid)
                for old_id in promoted_from:
                    if old_id in lst:
                        lst.remove(old_id)

        # Check which W-IDs in pending_works exist in the frozen base generation -> suppress base docid
        w_ids_in_chunk = [w for w in pending_works if w.startswith("W")]
        base_hits = _base_works_existing(b, base_gen, w_ids_in_chunk)

        work_rows: list[dict[str, Any]] = []
        ident_rows: list[dict[str, Any]] = []
        mc_docs: list[tuple[int, dict[str, Any]]] = []

        # Tombstones for promoted/superseded OVL IDs
        if tombstone_work_ids:
            old_ident_pairs = _query_identifiers_for_work(b, db, list(tombstone_work_ids))
            for old_id, (target_id, reason) in tombstone_work_ids.items():
                seq = next_seq()
                old_docid = (
                    int(existing_works[old_id]["manticore_docid"])
                    if old_id in existing_works
                    else overlay_manticore_docid(old_id)
                )
                work_rows.append(
                    {
                        "canonical_key": old_id,
                        "work_id": old_id,
                        "manticore_docid": old_docid,
                        "source": source,
                        "publication_year": 0,
                        "doi": "",
                        "arxiv_id": "",
                        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "updated_seq": seq,
                        "deleted": 1,
                        "raw": "{}",
                    }
                )
                alias_rows.append(
                    {
                        "old_id": old_id,
                        "target_id": target_id,
                        "reason": reason,
                        "updated_seq": seq,
                    }
                )
            for sch, val, old_id in old_ident_pairs:
                ident_rows.append(
                    {
                        "scheme": sch,
                        "value": val,
                        "work_id": old_id,
                        "updated_seq": next_seq(),
                        "deleted": 1,
                    }
                )

        # Upsert live works, identifiers, suppressed_base_ids, and Manticore projections
        for wid, it in pending_works.items():
            seq = next_seq()
            raw_str = orjson.dumps(it["raw"]).decode("utf-8")
            work_rows.append(
                {
                    "canonical_key": it["canonical_key"],
                    "work_id": wid,
                    "manticore_docid": int(it["manticore_docid"]),
                    "source": it["source"],
                    "publication_year": int(it["publication_year"] or 0),
                    "doi": it["doi"],
                    "arxiv_id": it["arxiv_id"],
                    "updated_at": it["updated_at"],
                    "updated_seq": seq,
                    "deleted": 0,
                    "raw": raw_str,
                }
            )
            for sch, val in it["identifiers"]:
                ident_rows.append(
                    {
                        "scheme": sch,
                        "value": val,
                        "work_id": wid,
                        "updated_seq": seq,
                        "deleted": 0,
                    }
                )
            if wid in base_hits:
                num = model.numeric_id(wid)
                if num is not None and num > 0:
                    suppressed_rows.append(
                        {
                            "base_numeric_id": int(num),
                            "work_id": wid,
                            "reason": "overlay_updated",
                            "updated_seq": seq,
                        }
                    )
                    stats["suppressed_base"] += 1
            if mc_client is not None:
                doc_key, mc_doc = project_overlay_for_manticore(
                    wid,
                    int(it["manticore_docid"]),
                    it["raw"],
                    layout=layout,
                    source_version=seq,
                    source=it["source"],
                )
                mc_docs.append((doc_key, mc_doc))

        _insert_overlay_rows(b, db, "overlay_works", work_rows)
        _insert_overlay_rows(b, db, "overlay_identifiers", ident_rows)
        _insert_overlay_rows(b, db, "overlay_id_aliases", alias_rows)
        _insert_overlay_rows(b, db, "overlay_suppressed_base_ids", suppressed_rows)

        if mc_client is not None and table is not None:
            if mc_delete_docids:
                manticore_delete_ids(mc_client, table, sorted(mc_delete_docids))
            if mc_docs:
                mc_client.bulk(table, mc_docs)

    return stats


def ingest_lithub_enrichment_records(
    b: Backend,
    records: list[dict[str, Any]],
    *,
    db_name: str | None = None,
    batch_chunk: int = 1000,
) -> dict[str, int]:
    """Upsert lithub_enrichment sidecar records without touching Manticore or suppressed_base_ids."""
    db = ensure_schema(b, db_name)
    upserted = 0
    skipped = 0

    for start in range(0, len(records), max(1, int(batch_chunk))):
        chunk = records[start : start + max(1, int(batch_chunk))]
        rows: list[dict[str, Any]] = []
        for rec in chunk:
            if not isinstance(rec, dict):
                skipped += 1
                continue
            doc_id = str(rec.get("doc_id") or "").strip()
            oa_id = _normalize_work_id_candidate(rec.get("openalex_id")) or ""
            norm_doi = model.doi(rec.get("doi")) or ""
            norm_arxiv = normalize_arxiv_id(rec.get("arxiv_id")) or ""

            keys: list[str] = []
            if oa_id:
                keys.append("work:" + oa_id)
            if norm_doi:
                keys.append("doi:" + norm_doi)
                keys.append("work:OVL:doi:" + norm_doi)
            if norm_arxiv:
                keys.append("arxiv:" + norm_arxiv)
                keys.append("work:OVL:arxiv:" + norm_arxiv)
            if doc_id:
                keys.append("doc:" + doc_id)

            if not keys:
                skipped += 1
                continue

            payload_obj = {
                "doc_id": doc_id or None,
                "openalex_id": oa_id or None,
                "doi": norm_doi or None,
                "arxiv_id": norm_arxiv or None,
                "version_group_id": rec.get("version_group_id"),
                "pub_year": rec.get("pub_year"),
                "bucket": rec.get("bucket"),
                "tier": rec.get("tier"),
                "status": rec.get("status"),
                "fulltext_available": bool(rec.get("fulltext_available", False)),
                "is_preprint_fallback": bool(rec.get("is_preprint_fallback", False)),
                "domain_tags": list(rec.get("domain_tags") or []),
                "article_kind": rec.get("article_kind"),
                "queue_tier": rec.get("queue_tier"),
                "taxonomy_version": rec.get("taxonomy_version"),
                "has_alphaxiv_overview": bool(rec.get("has_alphaxiv_overview", False)),
                "has_local_summary": bool(rec.get("has_local_summary", False)),
                "year_release_id": rec.get("year_release_id"),
                "updated_at": rec.get("updated_at") or datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            payload_str = orjson.dumps(payload_obj).decode("utf-8")
            seq = next_seq()
            for lk in dict.fromkeys(keys):
                rows.append(
                    {
                        "lookup_key": lk,
                        "doc_id": doc_id,
                        "openalex_id": oa_id,
                        "doi": norm_doi,
                        "arxiv_id": norm_arxiv,
                        "payload": payload_str,
                        "updated_seq": seq,
                    }
                )
            upserted += 1

        _insert_overlay_rows(b, db, "overlay_lithub_enrichment", rows)

    return {"enrichments_upserted": upserted, "skipped_invalid": skipped}


def record_batch_receipt(b: Backend, receipt: dict[str, Any], *, db_name: str | None = None) -> None:
    db = ensure_schema(b, db_name)
    row = {
        "job_id": str(receipt.get("job_id") or ""),
        "idempotency_key": str(receipt.get("idempotency_key") or ""),
        "batch_kind": str(receipt.get("batch_kind") or "meta_delta"),
        "source": str(receipt.get("source") or "unknown"),
        "manifest_sha256": str(receipt.get("manifest_sha256") or ""),
        "status": str(receipt.get("status") or "committed"),
        "inserted": int(receipt.get("inserted") or 0),
        "updated": int(receipt.get("updated") or 0),
        "promoted": int(receipt.get("promoted") or 0),
        "suppressed_base": int(receipt.get("suppressed_base") or 0),
        "enrichments_upserted": int(receipt.get("enrichments_upserted") or 0),
        "skipped_invalid": int(receipt.get("skipped_invalid") or 0),
        "committed_at": str(
            receipt.get("committed_at") or datetime.datetime.now(datetime.timezone.utc).isoformat()
        ),
    }
    _insert_overlay_rows(b, db, "overlay_batches", [row])


def update_watermark(
    b: Backend,
    source: str,
    batch_id: str,
    latest_record_date: str,
    added_count: int,
    *,
    db_name: str | None = None,
) -> None:
    db = ensure_schema(b, db_name)
    src = str(source or "unknown").strip() or "unknown"
    prev_rows = b.ch(
        f"SELECT latest_record_date, record_count FROM {db}.overlay_watermarks FINAL "
        f"WHERE source={sql_string(src)} FORMAT JSONEachRow"
    )
    prev_date = prev_rows[0]["latest_record_date"] if prev_rows else ""
    prev_count = int(prev_rows[0]["record_count"]) if prev_rows else 0
    best_date = max(prev_date or "", latest_record_date or "")
    row = {
        "source": src,
        "latest_batch_id": str(batch_id or ""),
        "latest_record_date": best_date,
        "record_count": prev_count + max(0, int(added_count)),
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "updated_seq": next_seq(),
    }
    _insert_overlay_rows(b, db, "overlay_watermarks", [row])


def _active_pointer_path() -> Path:
    return _config_mod.ROOT / "var" / OVERLAY_STATE_FILE


def refresh_active_pointer(
    b: Backend,
    *,
    db_name: str | None = None,
    mc_table: str | None = None,
    layout: str = "native_v2",
    base_generation: str | None = None,
    compacted_at: str | None = None,
) -> dict[str, Any]:
    """Compute live Overlay statistics from ClickHouse and atomically publish var/overlay-active.json."""
    ocfg = overlay_config()
    db = checked_db_name(db_name or ocfg["database"])
    table = checked_name(mc_table or ocfg["manticore_table"])

    works_count = int(
        b.ch(f"SELECT count() n FROM {db}.overlay_works FINAL WHERE deleted=0 FORMAT JSONEachRow")[0]["n"]
    )
    enrichment_count = int(
        b.ch(f"SELECT uniqExact(doc_id) n FROM {db}.overlay_lithub_enrichment FINAL WHERE doc_id != '' FORMAT JSONEachRow")[0]["n"]
    )
    if enrichment_count == 0:
        enrichment_count = int(
            b.ch(f"SELECT count() n FROM {db}.overlay_lithub_enrichment FINAL FORMAT JSONEachRow")[0]["n"]
        )
    suppressed_count = int(
        b.ch(f"SELECT count() n FROM {db}.overlay_suppressed_base_ids FINAL FORMAT JSONEachRow")[0]["n"]
    )
    alias_count = int(
        b.ch(f"SELECT count() n FROM {db}.overlay_id_aliases FINAL FORMAT JSONEachRow")[0]["n"]
    )
    wm_rows = b.ch(
        f"SELECT source, latest_batch_id, latest_record_date, record_count, updated_at "
        f"FROM {db}.overlay_watermarks FINAL ORDER BY source FORMAT JSONEachRow"
    )
    watermarks = {
        r["source"]: {
            "latest_batch_id": r["latest_batch_id"],
            "latest_record_date": r["latest_record_date"],
            "record_count": int(r["record_count"]),
            "updated_at": r["updated_at"],
        }
        for r in wm_rows
    }

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    prev_state = overlay_state(use_cache=False)
    gen_id = f"ovl_{int(time.time() * 1000)}_{next_seq() % 100000:05d}"
    state = {
        "schema": 1,
        "ready": True,
        "overlay_generation": gen_id,
        "database": db,
        "manticore_table": table,
        "physical_layout": layout,
        "base_generation": base_generation or _active_base_generation(),
        "works_count": works_count,
        "enrichment_count": enrichment_count,
        "suppressed_base_count": suppressed_count,
        "alias_count": alias_count,
        "watermarks_by_source": watermarks,
        "updated_at": now_iso,
        "last_compacted_at": compacted_at or prev_state.get("last_compacted_at"),
    }
    atomic_json(_active_pointer_path(), state)
    return state


def compact(
    b: Backend,
    mc_client: Any | None = None,
    *,
    db_name: str | None = None,
    mc_table: str | None = None,
    layout: str = "native_v2",
    base_generation: str | None = None,
) -> dict[str, Any]:
    """Run ReplacingMergeTree FINAL merges in oa_overlay and flush/optimize oa_overlay_works_rt."""
    ocfg = overlay_config()
    db = ensure_schema(b, db_name or ocfg["database"])
    table = checked_name(mc_table or ocfg["manticore_table"])
    optimized_tables: list[str] = []
    for tbl in (
        "overlay_works",
        "overlay_identifiers",
        "overlay_id_aliases",
        "overlay_lithub_enrichment",
        "overlay_suppressed_base_ids",
        "overlay_watermarks",
    ):
        b.ch(f"OPTIMIZE TABLE {db}.{tbl} FINAL")
        optimized_tables.append(f"{db}.{tbl}")

    mc_compacted = False
    if mc_client is not None:
        existing = {row.get("Index") or row.get("Table") for row in mc_client.rows("SHOW TABLES")}
        if table in existing:
            mc_client.sql(f"FLUSH RAMCHUNK {table}")
            mc_client.sql(f"OPTIMIZE TABLE {table}")
            mc_compacted = True

    compacted_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state = refresh_active_pointer(
        b,
        db_name=db,
        mc_table=table,
        layout=layout,
        base_generation=base_generation,
        compacted_at=compacted_at,
    )
    return {
        "status": "committed",
        "compacted_at": compacted_at,
        "optimized_tables": optimized_tables,
        "manticore_compacted": mc_compacted,
        "manticore_table": table,
        "overlay_state": state,
    }


# ---------------------------------------------------------------------------
# Read-path helpers (strictly read-only; zero-cost no-op when Overlay absent)
# ---------------------------------------------------------------------------

def _stat_sig(path: Path):
    try:
        st = path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def overlay_state(*, use_cache: bool = True) -> dict[str, Any]:
    """Read var/overlay-active.json with stat-keyed manifest caching and DTFS replace resilience."""
    p = _active_pointer_path()
    sig = _stat_sig(p)
    if sig is None:
        return {"ready": False, "works_count": 0, "enrichment_count": 0, "suppressed_base_count": 0}

    def _load():
        for attempt, delay in enumerate((0.05, 0.15, 0.3, 0.0)):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                if attempt < 3:
                    time.sleep(delay)
                    continue
        return {"ready": False, "works_count": 0, "enrichment_count": 0, "suppressed_base_count": 0}

    if not use_cache:
        return _load()
    try:
        ttl = float(cached_config().get("manifest_cache_ttl", 2.0))
    except Exception:
        ttl = 0.0
    if ttl > 0:
        return hot_cache.get_manifest(("overlay_active", str(_config_mod.ROOT), sig), ttl, _load)
    return _load()


def overlay_ready() -> bool:
    return bool(overlay_state().get("ready"))


def resolve_aliases(b: Backend, work_ids: list[str]) -> dict[str, str]:
    """Resolve OVL:... -> W... (or chained) aliases; returns {input_id: resolved_id}."""
    state = overlay_state()
    if not state.get("ready") or not work_ids:
        return {w: w for w in work_ids}
    if int(state.get("alias_count", 0)) == 0:
        return {w: w for w in work_ids}
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    current = {w: w for w in work_ids}
    frontier = sorted({w for w in work_ids if isinstance(w, str) and w.startswith("OVL:")})
    for _ in range(MAX_ALIAS_HOPS):
        if not frontier:
            break
        try:
            rows = b.ch(
                f"SELECT old_id, target_id FROM {db}.overlay_id_aliases FINAL "
                f"WHERE old_id IN {sql_list(frontier)} FORMAT JSONEachRow"
            )
        except Exception:
            break
        if not rows:
            break
        step = {r["old_id"]: r["target_id"] for r in rows}
        next_frontier: list[str] = []
        for orig, cur in list(current.items()):
            if cur in step and step[cur] != cur:
                current[orig] = step[cur]
                if step[cur].startswith("OVL:"):
                    next_frontier.append(step[cur])
        frontier = sorted(set(next_frontier))
    return current


def resolve_alias(b: Backend, work_id: str) -> str:
    return resolve_aliases(b, [work_id]).get(work_id, work_id)


def resolve_overlay_identifiers(b: Backend, scheme: str, values: list[str]) -> dict[str, list[str]]:
    """Resolve scheme/values in oa_overlay.overlay_identifiers (supports doi/arxiv/pmid/pmcid/openalex)."""
    state = overlay_state()
    if not state.get("ready") or not values or int(state.get("works_count", 0)) == 0:
        return {}
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    clean = sorted({v for v in values if v})
    if not clean:
        return {}
    try:
        rows = b.ch(
            f"SELECT value, work_id FROM {db}.overlay_identifiers FINAL "
            f"WHERE scheme={sql_string(scheme)} AND value IN {sql_list(clean)} AND deleted=0 "
            "ORDER BY value, work_id FORMAT JSONEachRow"
        )
    except Exception:
        return {}
    raw_ids = [r["work_id"] for r in rows]
    aliases = resolve_aliases(b, raw_ids) if raw_ids else {}
    out: dict[str, list[str]] = {}
    for r in rows:
        target = aliases.get(r["work_id"], r["work_id"])
        lst = out.setdefault(r["value"], [])
        if target not in lst:
            lst.append(target)
    return out


def fetch_overlay_works(b: Backend, work_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch active overlay work JSON dicts keyed by requested (or resolved) work_id."""
    state = overlay_state()
    if not state.get("ready") or not work_ids or int(state.get("works_count", 0)) == 0:
        return {}
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    aliases = resolve_aliases(b, work_ids)
    targets = sorted(set(aliases.values()))
    if not targets:
        return {}
    try:
        rows = b.ch(
            f"SELECT work_id, raw FROM {db}.overlay_works FINAL "
            f"WHERE work_id IN {sql_list(targets)} AND deleted=0 FORMAT JSONEachRow"
        )
    except Exception:
        return {}
    by_target = {r["work_id"]: orjson.loads(r["raw"]) for r in rows}
    out: dict[str, dict[str, Any]] = {}
    for orig_id, target_id in aliases.items():
        if target_id in by_target:
            out[orig_id] = by_target[target_id]
            out[target_id] = by_target[target_id]
    return out


def fetch_overlay_works_by_docids(b: Backend, docids: list[int]) -> dict[int, tuple[str, dict[str, Any]]]:
    """Hydrate Manticore hits with docid >= OVERLAY_DOCID_BIT directly from oa_overlay.overlay_works."""
    state = overlay_state()
    if not state.get("ready") or not docids:
        return {}
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    nums = sorted({int(d) for d in docids if is_overlay_docid(d)})
    if not nums:
        return {}
    num_csv = ",".join(str(n) for n in nums)
    rows = b.ch(
        f"SELECT manticore_docid, work_id, raw FROM {db}.overlay_works FINAL "
        f"WHERE manticore_docid IN ({num_csv}) AND deleted=0 FORMAT JSONEachRow"
    )
    return {int(r["manticore_docid"]): (r["work_id"], orjson.loads(r["raw"])) for r in rows}


def list_recent_overlay_works(
    b: Backend,
    *,
    per_page: int = 25,
    page: int = 1,
    sort: str | None = None,
) -> tuple[int, list[tuple[str, dict[str, Any]]]]:
    """Return (total_active_count, [(work_id, work_dict), ...]) from oa_overlay.overlay_works."""
    state = overlay_state()
    if not state.get("ready") or int(state.get("works_count", 0)) == 0:
        return 0, []
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    limit = max(1, min(100, int(per_page)))
    offset = max(0, (max(1, int(page)) - 1) * limit)
    if sort in ("year:desc", "publication_year:desc"):
        order_sql = "publication_year DESC, updated_seq DESC, work_id ASC"
    elif sort in ("year:asc", "publication_year:asc"):
        order_sql = "publication_year ASC, updated_seq DESC, work_id ASC"
    elif sort == "id:asc":
        order_sql = "work_id ASC"
    elif sort == "id:desc":
        order_sql = "work_id DESC"
    else:
        order_sql = "updated_seq DESC, work_id ASC"
    try:
        cnt_rows = b.ch(
            f"SELECT count() n FROM {db}.overlay_works FINAL WHERE deleted=0 FORMAT JSONEachRow"
        )
        total = int(cnt_rows[0]["n"]) if cnt_rows else 0
        if total == 0 or offset >= total:
            return total, []
        rows = b.ch(
            f"SELECT work_id, raw FROM {db}.overlay_works FINAL "
            f"WHERE deleted=0 ORDER BY {order_sql} LIMIT {limit} OFFSET {offset} FORMAT JSONEachRow"
        )
        items = [(r["work_id"], orjson.loads(r["raw"])) for r in rows]
        if sort in ("cited_by_count:desc", "group_cited_by_groups:desc"):
            items.sort(key=lambda kv: (int(kv[1].get("cited_by_count") or 0), kv[0]), reverse=True)
        elif sort in ("cited_by_count:asc", "group_cited_by_groups:asc"):
            items.sort(key=lambda kv: (int(kv[1].get("cited_by_count") or 0), kv[0]))
        return total, items
    except Exception:
        return 0, []


def fetch_overlay_sources(b: Backend, work_ids: list[str]) -> dict[str, dict[str, str]]:
    state = overlay_state()
    if not state.get("ready") or not work_ids or int(state.get("works_count", 0)) == 0:
        return {}
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    clean = sorted({w for w in work_ids if w})
    if not clean:
        return {}
    try:
        rows = b.ch(
            f"SELECT work_id, source, updated_at FROM {db}.overlay_works FINAL "
            f"WHERE work_id IN {sql_list(clean)} AND deleted=0 FORMAT JSONEachRow"
        )
    except Exception:
        return {}
    return {r["work_id"]: {"source": r["source"], "updated_at": r["updated_at"]} for r in rows}


def fetch_lithub_enrichments(b: Backend, docs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Batch-fetch lithub_enrichment sidecars for a mapping of {work_id: work_record}."""
    state = overlay_state()
    if not state.get("ready") or not docs:
        return {}
    enr_count = int(state.get("enrichment_count", 0))
    works_count = int(state.get("works_count", 0))
    if enr_count == 0 and works_count == 0:
        return {}
    db = checked_db_name(state.get("database") or overlay_config()["database"])

    per_work_keys: dict[str, list[str]] = {}
    all_keys: set[str] = set()
    for wid, rec in docs.items():
        cands: list[str] = []
        if wid:
            cands.append("work:" + wid)
        d_val = model.doi(rec.get("doi")) or model.doi((rec.get("ids") or {}).get("doi"))
        if d_val:
            cands.append("doi:" + d_val)
        a_val = normalize_arxiv_id((rec.get("ids") or {}).get("arxiv"))
        if not a_val and isinstance(wid, str) and wid.startswith("OVL:arxiv:"):
            a_val = normalize_arxiv_id(wid[10:])
        if a_val:
            cands.append("arxiv:" + a_val)
        per_work_keys[wid] = cands
        all_keys.update(cands)

    by_key: dict[str, dict[str, Any]] = {}
    if enr_count > 0 and all_keys:
        try:
            rows = b.ch(
                f"SELECT lookup_key, payload FROM {db}.overlay_lithub_enrichment FINAL "
                f"WHERE lookup_key IN {sql_list(sorted(all_keys))} FORMAT JSONEachRow"
            )
            for r in rows:
                by_key[r["lookup_key"]] = orjson.loads(r["payload"])
        except Exception:
            pass

    ovl_sources = fetch_overlay_sources(b, list(docs)) if works_count > 0 else {}
    out: dict[str, dict[str, Any]] = {}
    for wid in docs:
        found = None
        for k in per_work_keys.get(wid, ()):
            if k in by_key:
                found = dict(by_key[k])
                break
        if wid in ovl_sources:
            if found is None:
                found = {
                    "in_overlay": True,
                    "overlay_source": ovl_sources[wid]["source"],
                    "overlay_updated_at": ovl_sources[wid]["updated_at"],
                }
            else:
                found["in_overlay"] = True
                found["overlay_source"] = ovl_sources[wid]["source"]
                found["overlay_updated_at"] = ovl_sources[wid]["updated_at"]
        if found is not None:
            out[wid] = found
    return out


def suppressed_base_ids(b: Backend) -> list[int]:
    """Return sorted numeric base IDs superseded by Overlay records (cached per overlay_generation)."""
    state = overlay_state()
    if not state.get("ready") or int(state.get("suppressed_base_count", 0)) == 0:
        return []
    db = checked_db_name(state.get("database") or overlay_config()["database"])
    gen = state.get("overlay_generation") or "none"

    def _load() -> list[int]:
        try:
            rows = b.ch(
                f"SELECT base_numeric_id FROM {db}.overlay_suppressed_base_ids FINAL "
                "ORDER BY base_numeric_id FORMAT JSONEachRow"
            )
            return [int(r["base_numeric_id"]) for r in rows]
        except Exception:
            return []

    try:
        cap = int(cached_config().get("hot_cache_meta_entries", 8000))
    except Exception:
        cap = 0
    if isinstance(b, Backend) and cap > 0:
        return hot_cache.get_meta(("overlay_suppressed", str(_config_mod.ROOT), gen), cap, _load)
    return _load()


def suppressed_base_to_overlay_docid(b: Backend, base_numeric_ids: list[int]) -> dict[int, int]:
    """Map overridden base numeric W-IDs to their active Overlay high-bit Manticore docid."""
    if not base_numeric_ids:
        return {}
    sup = set(suppressed_base_ids(b))
    out: dict[int, int] = {}
    for n in base_numeric_ids:
        ni = int(n)
        if ni in sup:
            out[ni] = overlay_manticore_docid(f"W{ni}")
    return out


def overlay_status(b: Backend | None = None) -> dict[str, Any]:
    """Summary payload for /v1/overlay/status, /capabilities, /status, and oa overlay-status."""
    ocfg = overlay_config()
    state = overlay_state()
    worker_ready = False
    try:
        from .manage import identity, state_path

        worker_ready = bool(identity(state_path("overlay-worker")))
    except Exception:
        worker_ready = False

    pending_jobs = 0
    jobs_dir = _config_mod.ROOT / "var/overlay/jobs"
    if jobs_dir.is_dir():
        for st_file in jobs_dir.glob("*/state.json"):
            try:
                st = json.loads(st_file.read_text(encoding="utf-8")).get("status")
                if st in ("queued", "running"):
                    pending_jobs += 1
            except (OSError, ValueError):
                pass

    return {
        "enabled": ocfg["enabled"],
        "ready": bool(state.get("ready")),
        "worker_ready": worker_ready,
        "database": state.get("database") or ocfg["database"],
        "manticore_table": state.get("manticore_table") or ocfg["manticore_table"],
        "overlay_generation": state.get("overlay_generation"),
        "base_generation": state.get("base_generation") or _active_base_generation(),
        "works_count": int(state.get("works_count") or 0),
        "enrichment_count": int(state.get("enrichment_count") or 0),
        "suppressed_base_count": int(state.get("suppressed_base_count") or 0),
        "alias_count": int(state.get("alias_count") or 0),
        "watermarks_by_source": state.get("watermarks_by_source") or {},
        "updated_at": state.get("updated_at"),
        "last_compacted_at": state.get("last_compacted_at"),
        "pending_jobs": pending_jobs,
        "auth": "X-Ingest-Key (Fail-Closed, independent of auth_required)",
        "endpoints": [
            "POST /v1/overlay/batches",
            "POST /v1/overlay/records",
            "GET /v1/overlay/batches/{job_id}",
            "GET /v1/overlay/status",
            "POST /v1/overlay/compact",
        ],
    }
