"""CLI download: python cli.py --keyword software --country US,IN --pages 3 --out csv -o tenders.csv

Examples:
  python cli.py --keyword "road construction" --format details --pages 5 -o road.csv
  python cli.py --ai "medical equipment tenders in usa" --out json -o med.json
  python cli.py --ids 149321930,6541456120 --out xlsx -o byid.xlsx
  python cli.py --keyword software --incremental --state state.json --out csv -o new.csv
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from tenders_client import (
    TenderSearch, UpstreamError, fetch_all, fetch_new, to_csv_bytes, to_xlsx_bytes,
)


def write(rows, fmt: str, out: str | None):
    if fmt == "json":
        data = json.dumps(rows, ensure_ascii=False, indent=2).encode()
    elif fmt == "xlsx":
        data = to_xlsx_bytes(rows)
    else:
        data = to_csv_bytes(rows)
    if out:
        Path(out).write_bytes(data)
        print(f"Wrote {len(rows)} tenders -> {out}")
    else:
        print(data.decode("utf-8-sig", "replace"))


async def amain(a) -> int:
    state = {}
    ts = None
    if a.incremental and a.state:
        p = Path(a.state)
        state = json.loads(p.read_text()) if p.exists() else {}
        ts = state.get(a.state_key)
    q = TenderSearch(
        id=[int(x) for x in a.ids.split(",") if x.strip()] if a.ids else None,
        query_id=a.query_id, keyword=a.keyword, ai_query=a.ai_query,
        country_iso=a.country.split(",") if a.country else None,
        format=a.format, **{"from": a.from_date}, to=a.to, rows=a.rows,
        orderby=a.orderby, sortby=a.sortby,
        next_tender_timestamp=ts if a.incremental else None,
    )
    try:
        if a.incremental:
            rows, next_ts, has_more = await fetch_new(q, max_pages=a.pages, contains=a.contains)
            print(f"{len(rows)} new tenders (has_more={has_more})")
            if a.state and not has_more and next_ts:
                state[a.state_key] = next_ts
                Path(a.state).write_text(json.dumps(state, indent=2))
                print(f"Saved next_tender_timestamp={next_ts} -> {a.state}")
        else:
            rows, _ = await fetch_all(q, max_pages=a.pages, contains=a.contains)
            print(f"{len(rows)} tenders")
    except UpstreamError as e:
        print(f"Upstream {e.status}: {e.body}")
        return 1
    write(rows, a.out, a.output)
    return 0


def main():
    p = argparse.ArgumentParser(description="Download tenders from TendersAPI")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--keyword")
    g.add_argument("--ai", dest="ai_query")
    g.add_argument("--query-id")
    g.add_argument("--ids", help="comma ids, e.g. 149321930,6541456120")
    p.add_argument("--country", help="comma ISO2, e.g. US,IN")
    p.add_argument("--from", dest="from_date", help="DD-MM-YYYY")
    p.add_argument("--to", help="DD-MM-YYYY")
    p.add_argument("--format", choices=["summary", "details"], default="details")
    p.add_argument("--rows", type=int, default=500)
    p.add_argument("--pages", type=int, default=5, help="max pages to fetch")
    p.add_argument("--orderby", choices=["id", "publish_date", "closing_date"], default="id")
    p.add_argument("--sortby", choices=["asc", "desc"], default="desc")
    p.add_argument("--contains", help="local post-filter substring")
    p.add_argument("--incremental", action="store_true", help="only new tenders since saved timestamp")
    p.add_argument("--state", default="state.json", help="file storing next_tender_timestamp")
    p.add_argument("--state-key", default="default", help="key inside state file (one per search)")
    p.add_argument("--out", choices=["csv", "json", "xlsx"], default="csv")
    p.add_argument("-o", "--output", help="output file (default: stdout)")
    a = p.parse_args()
    raise SystemExit(asyncio.run(amain(a)))


if __name__ == "__main__":
    main()
