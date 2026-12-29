"""FastAPI app for TendersAPI — search / filter / download tenders.

Run:  uvicorn main:app --reload --port 8000
Docs: http://127.0.0.1:8000/docs   UI: http://127.0.0.1:8000/
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Optional

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from tenders_client import (
    PRESETS, TARGET_COUNTRIES, TenderSearch, UpstreamError, fetch_all, fetch_new,
    fetch_preset, filter_closing, get_api_key, search as upstream_search,
    to_csv_bytes, to_xlsx_bytes,
)

app = FastAPI(title="TendersAPI extractor", version="1.0.0")


def err(e: UpstreamError) -> HTTPException:
    detail = e.body if isinstance(e.body, dict) else {"message": str(e.body)}
    return HTTPException(status_code=e.status, detail=detail)


class ExportRequest(TenderSearch):
    """Search body + local/bulk options for /api/tenders/export."""

    pages: int = Query(20, ge=1, le=200, description="Max pages to pull (rows×pages)")
    format_out: str = Query("csv", pattern="^(csv|json|xlsx)$")
    contains: Optional[str] = Query(None, description="Local post-filter over title/description/etc.")
    closing_days: Optional[int] = Field(
        None, ge=0, le=365,
        description="Keep only tenders closing within N days from today (not expired); None=off")


class NewRequest(TenderSearch):
    max_pages: int = Query(20, ge=1, le=200)
    contains: Optional[str] = None


@app.get("/health")
async def health():
    return {"ok": True, "api_key_configured": bool(get_api_key())}


@app.post("/api/tenders")
async def search_tenders(body: TenderSearch):
    """Single upstream search (pass-through). See docs for all fields."""
    try:
        return await upstream_search(body.to_payload())
    except UpstreamError as e:
        raise err(e)


@app.get("/api/tenders")
async def search_tenders_get(
    keyword: Optional[str] = None,
    ai_query: Optional[str] = None,
    query_id: Optional[str] = None,
    country: Optional[str] = Query(None, description="Comma list, e.g. US,IN"),
    format: str = "summary",
    from_date: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = None,
    page: int = 1,
    rows: int = Query(10, ge=1, le=500),
    orderby: str = "id",
    sortby: str = "desc",
    next_tender_timestamp: Optional[str] = None,
    target: bool = Query(False, description="Restrict to BD + South Asia + Oceania + Africa"),
):
    """Browser/curl-friendly version of POST /api/tenders."""
    body = TenderSearch(
        keyword=keyword, ai_query=ai_query, query_id=query_id,
        country_iso=(country.split(",") if country else TARGET_COUNTRIES if target else None),
        format=format, **{"from": from_date}, to=to, page=page, rows=rows,
        orderby=orderby, sortby=sortby,
        next_tender_timestamp=next_tender_timestamp,
    )
    try:
        return await upstream_search(body.to_payload())
    except UpstreamError as e:
        raise err(e)


def _file_response(rows: list[dict], fmt: str, filename: str) -> Response:
    if fmt == "json":
        return JSONResponse(rows, media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{filename}.json"'})
    if fmt == "xlsx":
        return Response(to_xlsx_bytes(rows),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    return Response(to_csv_bytes(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'})


@app.post("/api/tenders/export")
async def export_tenders(body: ExportRequest):
    """Bulk download: paginate upstream, apply local `contains`, return file."""
    q = TenderSearch(**body.model_dump(by_alias=True, exclude={"pages", "format_out", "contains", "closing_days"}))
    try:
        rows, _ = await fetch_all(q, max_pages=body.pages, contains=body.contains)
        rows = filter_closing(rows, days=body.closing_days)
    except UpstreamError as e:
        raise err(e)
    except ValueError as e:
        raise HTTPException(422, str(e))
    label = body.keyword or body.ai_query or body.query_id or "tenders"
    return _file_response(rows, body.format_out, f"tenders-{abs(hash(label)) % 10**8}")


@app.get("/api/tenders/download")
async def download_tenders(
    keyword: Optional[str] = None,
    ai_query: Optional[str] = None,
    query_id: Optional[str] = None,
    country: Optional[str] = Query(None, description="Comma list, e.g. US,IN"),
    format: str = "details",  # response format (summary|details)
    from_date: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = None,
    rows: int = Query(500, ge=1, le=500),
    pages: int = Query(5, ge=1, le=200),
    out: str = Query("csv", pattern="^(csv|json|xlsx)$", description="File format"),
    contains: Optional[str] = None,
    closing_days: Optional[int] = Query(None, ge=0, le=365,
                                       description="Keep only closing within N days (not expired)"),
    target: bool = Query(False, description="Restrict to BD + South Asia + Oceania + Africa"),
):
    """Bulk download via GET (handy from a browser). Paginates up to `pages`×`rows`."""
    q = TenderSearch(
        keyword=keyword, ai_query=ai_query, query_id=query_id,
        country_iso=(country.split(",") if country else TARGET_COUNTRIES if target else None),
        format=format, **{"from": from_date}, to=to, rows=rows,
    )
    try:
        dl, _ = await fetch_all(q, max_pages=pages, contains=contains)
        dl = filter_closing(dl, days=closing_days)
    except UpstreamError as e:
        raise err(e)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _file_response(dl, out, "tenders")


class PresetRequest(BaseModel):
    preset: str = "tech"
    terms: Optional[list[str]] = None  # override preset terms
    days: int = Field(10, ge=0, le=365, description="Closing within N days (not expired)")
    pages: int = Field(2, ge=1, le=50, description="Pages per term")
    rows: int = Field(100, ge=1, le=500, description="Rows per page, per term")
    country_iso: Optional[list[str]] = None
    limit: int = Field(5, ge=1, le=20, description="Best N results only (default 5)")
    target_only: bool = Field(True, description="BD + South Asia + Oceania + Africa only")
    max_value_usd: Optional[float] = Field(300_000, ge=0, description="Annual turnover cap (USD, est.); None=off")


@app.get("/api/presets")
async def presets():
    today = date.today()
    return {"presets": PRESETS, "today": today.isoformat(),
            "default_days": 10, "default_window_to": (today + timedelta(days=10)).isoformat()}


@app.post("/api/tenders/preset")
async def tender_preset(body: PresetRequest):
    """Run a preset (one keyword search per term), dedupe, keep closing ≤ today+days."""
    terms = body.terms or PRESETS.get(body.preset)
    if not terms:
        raise HTTPException(422, f"Unknown preset {body.preset!r}; choices: {sorted(PRESETS)} (or send terms)")
    data, meta = await fetch_preset(terms, days=body.days, pages=body.pages, rows=body.rows,
                                     country_iso=body.country_iso, limit=body.limit,
                                     target_only=body.target_only, max_value_usd=body.max_value_usd)
    return {"count": len(data), **meta, "data": data}


@app.get("/api/tenders/preset")
async def tender_preset_get(
    preset: str = "tech", days: int = Query(10, ge=0, le=365),
    pages: int = Query(2, ge=1, le=50), rows: int = Query(100, ge=1, le=500),
    limit: int = Query(5, ge=1, le=20, description="Best N only"),
    target: bool = Query(True, description="BD + South Asia + Oceania + Africa only"),
    max_value_usd: float = Query(300_000, ge=0, description="Turnover cap USD est. (0=off)"),
    country: Optional[str] = None,
    out: str = Query("json", pattern="^(json|csv|xlsx)$"),
):
    """Preset via GET; out=csv|xlsx downloads a file."""
    terms = PRESETS.get(preset)
    if not terms:
        raise HTTPException(422, f"Unknown preset {preset!r}; choices: {sorted(PRESETS)}")
    data, meta = await fetch_preset(terms, days=days, pages=pages, rows=rows, limit=limit,
                                     country_iso=country.split(",") if country else None,
                                     target_only=target,
                                     max_value_usd=max_value_usd or None)
    if out == "json":
        return {"count": len(data), **meta, "data": data}
    return _file_response(data, out, f"tenders-{preset}-closing{days}d")


@app.post("/api/tenders/new")
async def new_tenders(body: NewRequest):
    """Only tenders since `next_tender_timestamp`. Save the returned value per search
    and send it back next run (only when has_more is false)."""
    q = TenderSearch(**body.model_dump(exclude={"max_pages", "contains"}))
    if q.id:
        raise HTTPException(422, "next_tender_timestamp does not work with id search")
    try:
        rows, next_ts, has_more = await fetch_new(q, max_pages=body.max_pages, contains=body.contains)
    except UpstreamError as e:
        raise err(e)
    return {"count": len(rows), "next_tender_timestamp": next_ts, "has_more": has_more, "data": rows}


DIST = Path(__file__).parent / "frontend" / "dist"
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", response_class=HTMLResponse)
async def ui():
    if (DIST / "index.html").exists():  # built shadcn frontend (Nascenia Tenders)
        return FileResponse(DIST / "index.html")
    today = date.today()
    dmy = lambda d: d.strftime("%d-%m-%Y")
    opts = "".join(f'<option value="{k}">{"Tech (ERP/software/app/AI/SaaS…)" if k == "tech" else k}</option>'
                   for k in PRESETS)
    chips = " · ".join(PRESETS["tech"])
    return _UI.format(today=today.isoformat(), plus10=(today + timedelta(days=10)).isoformat(),
                      from30=dmy(today - timedelta(days=30)), today_dmy=dmy(today), opts=opts, chips=chips)


_UI = """<!doctype html><html><head><title>Tenders extractor</title>
<style>body{{font-family:system-ui;margin:2rem;max-width:1000px}}label{{display:block;margin:.6rem 0 .2rem;font-weight:600}}
input,select{{padding:.4rem;width:100%}}button{{padding:.5rem 1rem;margin:.8rem .4rem 0 0;cursor:pointer}}
pre{{background:#111;color:#eee;padding:1rem;overflow:auto;max-height:45vh}}
table{{border-collapse:collapse;width:100%;margin-top:1rem}}td,th{{border:1px solid #ccc;padding:.3rem .5rem;text-align:left;font-size:.9rem}}
.note{{background:#eef6ff;border:1px solid #bcd;padding:.7rem 1rem;border-radius:6px}}
.chip{{display:inline-block;background:#e8e8e8;border-radius:12px;padding:.15rem .6rem;margin:.1rem;font-size:.85rem}}</style></head>
<body><h1>TendersAPI extractor</h1>
<div class=note><b>Prefilled for you:</b> target countries = <b>Bangladesh + South Asia + Oceania + Africa</b> ·
closing <b>not expired, ≤10 days</b> ({today} → {plus10}) · value ≤ <b>$300k turnover</b> (est. USD) · <b>best 5 only</b>.
Closing/value filters are applied locally (upstream has no closing-date filter).</div>
<form id=f>
<label>Preset <select id=preset>{opts}</select></label>
<div>Tech terms: {chips}</div>
<label>Keyword (exact phrase, prefilled) <input name=keyword value="ERP"></label>
<label>…or AI query <input name=ai_query placeholder="medical equipment tenders in usa"></label>
<label>Countries (comma ISO2, blank=all) <input name=country placeholder="US,IN,GB"></label>
<label><input id=target type=checkbox checked style="width:auto"> Target only: BD + South Asia + Oceania + Africa</label>
<label>Annual turnover (USD) — value cap, est. <input id=turnover type=number value=300000 min=0 step=1000></label>
<label>Published from (DD-MM-YYYY) <input name=from value="{from30}"></label>
<label>Published to (DD-MM-YYYY) <input name=to value="{today_dmy}"></label>
<label>Closing within days (not expired; blank=off) <input name=closing_days type=number value=10 min=0 max=365></label>
<label>Rows <input name=rows type=number value=50 min=1 max=500></label>
<label>Sort <select name=orderby><option>id</option><option>publish_date</option><option>closing_date</option></select>
<select name=sortby><option>desc</option><option>asc</option></select></label>
<label>Format <select name=format><option>summary</option><option>details</option></select></label>
<button type=submit>Search keyword</button>
<button type=button id=pbtn>▶ Run preset — best 5</button>
<button type=button id=pdl>Download preset CSV (best 5)</button>
<button type=button id=dl>Download keyword CSV</button></form>
<div id=tbl></div><pre id=out>Prefilled and ready. Click "Run preset — best 5".</pre>
<script>
const g=()=>{{const o={{}};for(const [k,v] of new FormData(f)) if(v!=="")o[k]=v;return o;}};
const links=t=>{{
 let L=t.resources||[];
 if(!L.length){{ if(t.notice_document)L.push({{label:'Notice document',url:t.notice_document}});
  (t.additional_documents||[]).forEach((d,i)=>L.push({{label:'Doc '+(i+1),url:d}}));
  if(t.purchaser_website)L.push({{label:'Purchaser website',url:t.purchaser_website}});}}
 return L.map(r=>{{let u=String(r.url);if(!u.includes('://'))u='https://'+u.replace(/^www\\./,'www.');
  return `<a href="${{u}}" target=_blank rel=noopener>${{r.label||'Link'}}</a>`;}}).join('<br>')||'—';}};
const dlOne=i=>{{const t=window._rows[i];const b=new Blob([JSON.stringify(t,null,2)],{{type:'application/json'}});
 const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='tender-'+(t.id||i)+'.json';a.click();}};
const render=j=>{{
 if(Array.isArray(j.data)){{window._rows=j.data;
  const best=[...j.data].sort((a,b)=>String(a.closing_date||'9999').localeCompare(String(b.closing_date||'9999'))).slice(0,5);
  tbl.innerHTML=best.length?'<p><b>Best '+best.length+'</b></p><table><tr><th>Closing</th><th>Ctry</th><th>Title</th><th>Value (est. USD)</th><th>Resources</th><th></th></tr>'+
   best.map((t,i)=>`<tr><td>${{t.closing_date||''}}</td><td>${{t.country_iso||''}}</td><td>${{t.title||''}}</td>
    <td>${{t.tender_value?t.tender_value+' '+t.currency:''}}${{t.est_value_usd!=null?'<br>≈ $'+t.est_value_usd.toLocaleString()+(t.within_turnover?' ✓≤$300k':''):''}}</td>
    <td>${{links(t)}}</td><td><button onclick="dlOne(${{j.data.indexOf(t)}})">Download</button></td></tr>`).join('')+'</table>'
   :'<p>No tenders match (target countries / ≤10 days / ≤ turnover).</p>';}}
 out.textContent=JSON.stringify(j,null,2);}};
const presetQ=out=>'/api/tenders/preset?preset='+preset.value+'&days='+(g().closing_days||10)
 +'&pages=2&rows=100&limit=5&target='+target.checked+'&max_value_usd='+(turnover.value||0)+'&out='+out;
f.onsubmit=async e=>{{e.preventDefault();const q=g();delete q.closing_days;if(target.checked&&!q.country)q.target='true';
 const r=await fetch('/api/tenders?'+new URLSearchParams(q));render(await r.json());}};
pbtn.onclick=async()=>{{out.textContent='Searching preset terms (best 5)…';
 const r=await fetch(presetQ('json'));render(await r.json());}};
pdl.onclick=()=>{{location.href=presetQ('csv');}};
dl.onclick=()=>{{const q={{...g(),pages:5,out:'csv'}};if(target.checked&&!q.country)q.target='true';location.href='/api/tenders/download?'+new URLSearchParams(q);}};
</script></body></html>"""


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
