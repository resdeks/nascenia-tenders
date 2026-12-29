"""TendersAPI client + shared request model (used by main.py and cli.py).

Docs: https://www.tendersapi.com/docs/api
Upstream: POST https://api.tendersapi.com/v1/tenders  (Bearer auth, max 500 rows/page)
Modes (exactly one, or none = latest tenders): id[] | query_id | keyword | ai_query
"""
from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime
from typing import Any, Literal, Optional

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

load_dotenv()  # reads ./.env in CWD

BASE_URL = os.getenv("TENDERSAPI_BASE_URL", "https://api.tendersapi.com/v1").rstrip("/")


def get_api_key() -> str:
    """Your .env currently uses `API=...`; accept the common alias names too."""
    for name in ("API", "TENDERSAPI_API_KEY", "API_KEY", "TENDERS_API_KEY"):
        if v := os.getenv(name, "").strip():
            return v
    return ""


class UpstreamError(Exception):
    def __init__(self, status: int, body: Any):
        self.status, self.body = status, body
        super().__init__(f"Upstream {status}: {body}")


_DATE_RE = re.compile(r"^\d{2}-\d{2}-\d{4}$")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


class TenderSearch(BaseModel):
    """Mirrors the upstream POST /v1/tenders body, with local validation."""

    id: Optional[list[int]] = None
    query_id: Optional[str] = None
    keyword: Optional[str] = None
    ai_query: Optional[str] = None
    country_iso: Optional[list[str]] = None
    format: Literal["summary", "details"] = "summary"
    from_: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None
    page: int = 1
    rows: int = Field(default=10, ge=1, le=500)
    orderby: Literal["id", "publish_date", "closing_date"] = "id"
    sortby: Literal["asc", "desc"] = "desc"
    next_tender_timestamp: Optional[str] = None

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _check(self):
        modes = [m for m in ("id", "query_id", "keyword", "ai_query") if getattr(self, m)]
        if len(modes) > 1:
            raise ValueError(f"Use exactly one search mode, got: {modes}")
        if self.keyword is not None and not self.keyword.strip():
            raise ValueError("keyword cannot be empty")
        if self.ai_query is not None and not self.ai_query.strip():
            raise ValueError("ai_query cannot be empty")
        if self.query_id is not None and len(self.query_id.strip()) != 10:
            raise ValueError("query_id must be the 10-character Query ID from the dashboard")
        if self.id and len(self.id) > 1000:
            raise ValueError("id accepts at most 1000 ids")
        if self.country_iso:
            bad = [c for c in self.country_iso if not re.fullmatch(r"[A-Za-z]{2}", c)]
            if bad:
                raise ValueError(f"country_iso must be 2-letter codes, bad: {bad}")
            self.country_iso = [c.upper() for c in dict.fromkeys(self.country_iso)]
        for field, val in (("from", self.from_), ("to", self.to)):
            if val:
                if not _DATE_RE.match(val):
                    raise ValueError(f"{field} must be DD-MM-YYYY, got {val!r}")
                datetime.strptime(val, "%d-%m-%Y")  # raises on impossible dates
        if self.next_tender_timestamp and not _TS_RE.match(self.next_tender_timestamp):
            raise ValueError("next_tender_timestamp must be 'YYYY-MM-DD HH:MM:SS'")
        self.page = max(1, self.page)
        return self

    def to_payload(self) -> dict[str, Any]:
        p = self.model_dump(by_alias=True, exclude_none=True)
        if self.id:  # id search: upstream ignores everything except id/format
            return {"id": self.id, "format": self.format}
        return p


async def search(payload: dict[str, Any]) -> dict[str, Any]:
    """One upstream call. Retries 429/5xx twice; ai_query gets a longer timeout."""
    key = get_api_key()
    if not key:
        raise UpstreamError(500, {"message": "No API key configured. Set API=... in .env"})
    timeout = 60 if payload.get("ai_query") else 30
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    last: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.post(f"{BASE_URL}/tenders", json=payload, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
            try:
                body = r.json()
            except ValueError:
                body = {"message": r.text[:500]}
            if r.status_code >= 400:
                raise UpstreamError(r.status_code, body)
            return body
        except httpx.HTTPError as e:  # timeouts, disconnects, DNS/TLS, ...
            last = e
            if attempt == 2:
                msg = (f"Upstream timeout after {timeout}s" if isinstance(e, httpx.TimeoutException)
                       else f"Upstream connection failed: {e}")
                raise UpstreamError(504 if isinstance(e, httpx.TimeoutException) else 502,
                                      {"message": msg})
            await asyncio.sleep(1.5 * (attempt + 1))
        except UpstreamError:
            raise
    raise UpstreamError(504, {"message": str(last)})


def apply_contains(data: list[dict], contains: Optional[str]) -> list[dict]:
    """Optional local post-filter: case-insensitive substring over the whole record."""
    if not contains:
        return data
    needle = contains.lower()
    return [t for t in data if needle in str(t).lower()]


# --- closing-date window (upstream cannot filter by closing_date) -----------

def closing_window(days: int = 10, today=None) -> tuple:
    """(today, today+days). Defaults: closing within the next `days`, not expired."""
    from datetime import date as _d, timedelta
    t = today or _d.today()
    return t, t + timedelta(days=days)


def filter_closing(data: list[dict], days: Optional[int] = 10, today=None) -> list[dict]:
    """Keep tenders with today <= closing_date <= today+days, sorted by closing_date.

    Rows with missing/unparseable closing_date are dropped when filtering,
    since they cannot be verified as not-expired.
    """
    if days is None:
        return data
    lo, hi = closing_window(days, today)
    out = []
    for t in data:
        try:
            c = datetime.strptime(str(t.get("closing_date", ""))[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if lo <= c <= hi:
            out.append(t)
    return sorted(out, key=lambda t: str(t.get("closing_date", "")))


# --- target regions: Bangladesh + South Asia + Oceania + Africa only -------
TARGET_COUNTRIES: list[str] = (
    # South Asia (BD first)
    ["BD", "IN", "PK", "LK", "NP", "BT", "MV", "AF"]
    # Oceania
    + ["AU", "NZ", "PG", "FJ", "SB", "VU", "NC", "PF", "GU", "AS", "WS", "TO",
       "KI", "MH", "FM", "PW", "NR", "TV", "CK", "NU"]
    # Africa
    + ["DZ", "AO", "BJ", "BW", "BF", "BI", "CV", "CM", "CF", "TD", "KM", "CG", "CD",
       "CI", "DJ", "EG", "GQ", "ER", "SZ", "ET", "GA", "GM", "GH", "GN", "GW", "KE",
       "LS", "LR", "LY", "MG", "MW", "ML", "MR", "MU", "MA", "MZ", "NA", "NE", "NG",
       "RW", "ST", "SN", "SC", "SL", "SO", "ZA", "SS", "SD", "TZ", "TG", "TN", "UG",
       "ZM", "ZW"]
)
TARGET_SET = set(TARGET_COUNTRIES)


def in_target(t: dict) -> bool:
    return str(t.get("country_iso", "")).upper() in TARGET_SET


def resource_links(t: dict) -> list[dict]:
    """External resource links from a tender: notice doc, extra docs, purchaser site."""
    out: list[dict] = []

    def add(label, url):
        if url and str(url).strip():
            u = str(url).strip()
            if "://" not in u and not u.startswith("www."):
                u = "https://" + u
            elif u.startswith("www."):
                u = "https://" + u
            out.append({"label": label, "url": u})

    add("Notice document", t.get("notice_document"))
    docs = t.get("additional_documents") or []
    if isinstance(docs, str):
        docs = [docs]
    for i, d in enumerate(docs, 1):
        add(f"Additional document {i}", d if isinstance(d, str) else (d or {}).get("url") if isinstance(d, dict) else None)
    add("Purchaser website", t.get("purchaser_website"))
    return out


# Rough FX to USD for turnover matching (estimate only; update when precision matters)
FX_TO_USD = {"USD": 1.0, "INR": 1 / 83, "BDT": 1 / 110, "PKR": 1 / 280, "LKR": 1 / 320,
             "NPR": 1 / 133, "ZAR": 1 / 18, "NGN": 1 / 1550, "KES": 1 / 129, "EGP": 1 / 48,
             "GHS": 1 / 15, "AUD": 0.66, "NZD": 0.60, "AED": 1 / 3.67}


def est_usd(t: dict) -> Optional[float]:
    """Estimated tender value in USD, or None if value/currency unknown."""
    try:
        v = float(str(t.get("tender_value", "")).replace(",", ""))
    except (ValueError, TypeError):
        return None
    fx = FX_TO_USD.get(str(t.get("currency", "USD")).upper())
    return round(v * fx) if fx else None


def rank_best(rows: list[dict], limit: int = 5, max_value_usd: Optional[float] = None) -> list[dict]:
    """Best = within turnover first, then closing soonest, then newest posting. Cap at `limit`.
    If max_value_usd set, drop tenders known to exceed it (unknown-value rows kept, ranked last)."""
    def group(t):
        e = est_usd(t)
        if max_value_usd is not None and e is not None and e > max_value_usd:
            return 2  # over turnover
        return 0 if (max_value_usd is not None and e is not None) else 1

    r = sorted(rows, key=lambda t: str(t.get("posting_date", "")), reverse=True)
    r = sorted(r, key=lambda t: str(t.get("closing_date") or "9999-12-31"))
    r = sorted(r, key=group)
    if max_value_usd is not None:
        r = [t for t in r if group(t) < 2]
    return r[:limit]


# --- presets: one exact-phrase keyword search per term (credit per search) --

PRESETS: dict[str, list[str]] = {
    "tech": [
        "ERP", "software development", "app development", "AI development",
        "custom software development", "SaaS development", "mobile app development",
        "web development", "ERP implementation", "application development",
    ],
    "erp": ["ERP", "ERP implementation", "ERP software", "enterprise resource planning"],
    "software_dev": ["software development", "custom software development",
                     "application development", "software"],
    "app_dev": ["app development", "mobile app development", "application development"],
}


async def fetch_preset(
    terms: list[str], days: int = 10, pages: int = 2, rows: int = 100,
    country_iso: Optional[list[str]] = None, fmt: str = "details",
    today=None, limit: int = 5, target_only: bool = True,
    max_value_usd: Optional[float] = 300_000,
) -> tuple[list[dict], dict]:
    """Search each term, dedupe by id, keep closing within `days` (not expired),
    target regions only, return the best `limit` (default 5) with resource links."""
    if target_only and not country_iso:
        country_iso = TARGET_COUNTRIES
    lo, hi = closing_window(days, today)
    seen: dict[str, dict] = {}
    errors: list[dict] = []
    for term in terms:
        q = TenderSearch(keyword=term, country_iso=country_iso, rows=rows, format=fmt)  # type: ignore[arg-type]
        try:
            found, _ = await fetch_all(q, max_pages=pages)
        except UpstreamError as e:
            errors.append({"term": term, "status": e.status, "detail": e.body})
            continue
        for t in found:
            if t.get("id") is not None and str(t["id"]) not in seen:
                seen[str(t["id"])] = t
    data = filter_closing(list(seen.values()), days=days, today=today)
    if target_only:
        data = [t for t in data if in_target(t)]
    data = rank_best(data, limit=limit, max_value_usd=max_value_usd)
    enriched = []
    for t in data:
        e = est_usd(t)
        t = {**t, "resources": resource_links(t), "est_value_usd": e,
             "within_turnover": (e is not None and max_value_usd is not None and e <= max_value_usd)}
        enriched.append(t)
    meta = {"window_from": lo.isoformat(), "window_to": hi.isoformat(),
            "days": days, "terms_searched": terms, "errors": errors,
            "limit": limit, "target_only": target_only, "max_value_usd": max_value_usd,
            "target_countries": TARGET_COUNTRIES if target_only else (country_iso or [])}
    return enriched, meta


async def fetch_all(
    q: TenderSearch, max_pages: int = 20, contains: Optional[str] = None
) -> tuple[list[dict], dict]:
    """Paginate a search (not for id mode / incremental). Returns (rows, last_response)."""
    if q.id:
        resp = await search(q.to_payload())
        return apply_contains(resp.get("data") or [], contains), resp
    rows: list[dict] = []
    last: dict = {}
    for page in range(1, max_pages + 1):
        q.page = page
        last = await search(q.to_payload())
        batch = last.get("data") or []
        rows.extend(batch)
        if not batch or len(batch) < q.rows:
            break
    return apply_contains(rows, contains), last


async def fetch_new(
    q: TenderSearch, max_pages: int = 20, contains: Optional[str] = None
) -> tuple[list[dict], Optional[str], bool]:
    """Incremental pull via next_tender_timestamp (docs §'Fetch only new tenders').

    Keep sending the SAME incoming timestamp while paging; only adopt the
    response timestamp once has_more is false. Returns (rows, next_ts, has_more).
    """
    token = q.next_tender_timestamp or ""
    rows: list[dict] = []
    next_ts, has_more = token or None, False
    for page in range(1, max_pages + 1):
        q.page, q.rows = page, 500
        q.next_tender_timestamp = token or None
        resp = await search(q.to_payload())
        rows.extend(resp.get("data") or [])
        has_more = bool(resp.get("has_more"))
        if not has_more:
            next_ts = resp.get("next_tender_timestamp") or token or None
            break
    else:
        has_more = True  # hit max_pages guard; caller keeps old token
    return apply_contains(rows, contains), next_ts, has_more


# ---- file rendering ---------------------------------------------------------

def flatten(t: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in t.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        elif isinstance(v, list):
            out[key] = "; ".join(str(x) if not isinstance(x, dict) else str(x) for x in v)
        else:
            out[key] = v
    return out


def to_csv_bytes(rows: list[dict]) -> bytes:
    import csv, io

    flat = [flatten(r) for r in rows]
    headers: list[str] = []
    for r in flat:
        for k in r:
            if k not in headers:
                headers.append(k)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore")
    w.writeheader()
    w.writerows(flat)
    return buf.getvalue().encode("utf-8-sig")  # BOM: Excel-friendly


def to_xlsx_bytes(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    flat = [flatten(r) for r in rows]
    headers: list[str] = []
    for r in flat:
        for k in r:
            if k not in headers:
                headers.append(k)
    wb = Workbook()
    ws = wb.active
    ws.title = "tenders"
    ws.append(headers)
    for r in flat:
        ws.append([r.get(h, "") for h in headers])
    import io as _io

    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
