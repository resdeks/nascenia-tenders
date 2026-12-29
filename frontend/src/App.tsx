import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle, Building2, CalendarClock, Download, ExternalLink, FileText,
  Globe2, Loader2, Play, Search, Sparkles, Wallet,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Resource = { label: string; url: string };
type Tender = {
  id?: string | number;
  country_iso?: string;
  title?: string;
  purchaser_name?: string;
  posting_date?: string;
  closing_date?: string;
  tender_value?: string;
  currency?: string;
  est_value_usd?: number | null;
  within_turnover?: boolean;
  notice_document?: string;
  additional_documents?: string[];
  purchaser_website?: string;
  resources?: Resource[];
  [k: string]: unknown;
};

const dmy = (d: Date) =>
  `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()}`;

function resourcesOf(t: Tender): Resource[] {
  if (t.resources?.length) return t.resources;
  const out: Resource[] = [];
  if (t.notice_document) out.push({ label: "Notice document", url: t.notice_document });
  (t.additional_documents || []).forEach((u, i) => out.push({ label: `Document ${i + 1}`, url: u }));
  if (t.purchaser_website) out.push({ label: "Purchaser website", url: t.purchaser_website });
  return out;
}

function normUrl(u: string) {
  return u.includes("://") ? u : `https://${u}`;
}

function daysLeft(closing?: string) {
  if (!closing) return null;
  const c = new Date(closing + "T00:00:00").getTime();
  const now = new Date(); now.setHours(0, 0, 0, 0);
  return Math.round((c - now.getTime()) / 86400000);
}

export default function App() {
  const today = useMemo(() => new Date(), []);
  const from30 = dmy(new Date(today.getTime() - 30 * 86400000));
  const todayDmy = dmy(today);

  const [presets, setPresets] = useState<Record<string, string[]>>({});
  const [preset, setPreset] = useState("tech");
  const [keyword, setKeyword] = useState("ERP");
  const [country, setCountry] = useState("");
  const [targetOnly, setTargetOnly] = useState(true);
  const [from, setFrom] = useState(from30);
  const [to, setTo] = useState(todayDmy);
  const [closingDays, setClosingDays] = useState(10);
  const [turnover, setTurnover] = useState(300000);
  const [rows, setRows] = useState(50);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tenders, setTenders] = useState<Tender[]>([]);
  const [meta, setMeta] = useState<string>("");
  const [searched, setSearched] = useState(false);

  useEffect(() => {
    fetch("/api/presets").then(r => r.json()).then(j => setPresets(j.presets || {})).catch(() => {});
  }, []);

  const terms = presets[preset] || [];
  const windowTo = new Date(today.getTime() + closingDays * 86400000);

  async function runPreset() {
    setLoading(true); setError(""); setSearched(true);
    try {
      const p = new URLSearchParams({
        preset, days: String(closingDays), pages: "2", rows: "100", limit: "5",
        target: String(targetOnly), max_value_usd: String(turnover || 0), out: "json",
      });
      const r = await fetch(`/api/tenders/preset?${p}`);
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail?.message || JSON.stringify(j.detail || j));
      setTenders(j.data || []);
      setMeta(`Preset “${preset}” · ${j.terms_searched?.length || 0} terms searched · closing ${j.window_from} → ${j.window_to} · target regions · ≤ $${Number(j.max_value_usd || 0).toLocaleString()} est.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e)); setTenders([]);
    } finally { setLoading(false); }
  }

  async function runSearch() {
    setLoading(true); setError(""); setSearched(true);
    try {
      const q: Record<string, string> = { keyword, format: "details", from, rows: String(rows) };
      if (to) q.to = to;
      if (country) q.country = country; else if (targetOnly) q.target = "true";
      const r = await fetch(`/api/tenders?${new URLSearchParams(q)}`);
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail?.message || JSON.stringify(j.detail || j));
      let data: Tender[] = j.data || [];
      if (closingDays >= 0) {
        const lo = today.getTime(), hi = lo + closingDays * 86400000;
        data = data.filter(t => {
          const c = t.closing_date ? new Date(t.closing_date + "T00:00:00").getTime() : NaN;
          return c >= lo && c <= hi;
        });
      }
      data = [...data].sort((a, b) => String(a.closing_date || "9999").localeCompare(String(b.closing_date || "9999"))).slice(0, 5);
      setTenders(data);
      setMeta(`Keyword “${keyword}” · best 5 by closing date${targetOnly && !country ? " · target regions (BD + South Asia + Oceania + Africa)" : ""}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e)); setTenders([]);
    } finally { setLoading(false); }
  }

  function downloadOne(t: Tender) {
    const blob = new Blob([JSON.stringify(t, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `tender-${t.id ?? "record"}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const presetCsvUrl = `/api/tenders/preset?${new URLSearchParams({
    preset, days: String(closingDays), pages: "2", rows: "100", limit: "5",
    target: String(targetOnly), max_value_usd: String(turnover || 0), out: "csv",
  })}`;

  const selectCls =
    "flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

  return (
    <div className="min-h-screen">
      <header className="border-b bg-white/80 backdrop-blur sticky top-0 z-10">
        <div className="mx-auto max-w-6xl px-4 py-4 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow">
            <Building2 className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold leading-tight tracking-tight">Nascenia Tenders</h1>
            <p className="text-xs text-muted-foreground">Find tenders you can actually win — best 5, closing soon, in your markets.</p>
          </div>
          <div className="ml-auto hidden sm:flex gap-2">
            <Badge variant="secondary"><Globe2 className="mr-1 h-3 w-3" /> BD · South Asia · Oceania · Africa</Badge>
            <Badge variant="success"><CalendarClock className="mr-1 h-3 w-3" /> Not expired</Badge>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-6 space-y-6">
        <div className="flex flex-wrap gap-2">
          <Badge variant="outline"><Sparkles className="mr-1 h-3 w-3" /> Prefilled: closing ≤ {closingDays} days ({todayDmy} → {dmy(windowTo)})</Badge>
          <Badge variant="outline"><Wallet className="mr-1 h-3 w-3" /> Turnover cap ${turnover.toLocaleString()} est. USD</Badge>
          <Badge variant="outline">Best 5 only</Badge>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Filters</CardTitle>
            <CardDescription>
              Preset runs one exact-phrase search per term, keeps target-region tenders closing within {closingDays} days
              worth ≤ ${turnover.toLocaleString()} (est.), and shows the best 5.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <div className="space-y-2">
                <Label htmlFor="preset">Preset</Label>
                <select id="preset" className={selectCls} value={preset} onChange={e => setPreset(e.target.value)}>
                  {(Object.keys(presets).length ? Object.keys(presets) : ["tech"]).map(k => (
                    <option key={k} value={k}>{k === "tech" ? "Tech — ERP · software · app · AI · SaaS" : k}</option>
                  ))}
                </select>
                <div className="flex flex-wrap gap-1 pt-1">
                  {terms.map(t => <Badge key={t} variant="secondary" className="font-normal">{t}</Badge>)}
                </div>
              </div>
              <div className="space-y-2">
                <Label htmlFor="keyword">Keyword (single search)</Label>
                <Input id="keyword" value={keyword} onChange={e => setKeyword(e.target.value)} placeholder="ERP" />
              </div>
              <div className="space-y-2">
                <Label htmlFor="country">Countries (blank = below)</Label>
                <Input id="country" value={country} onChange={e => setCountry(e.target.value)} placeholder="BD,IN,AU,ZA…" />
              </div>
              <div className="space-y-2">
                <Label htmlFor="from">Published from (DD-MM-YYYY)</Label>
                <Input id="from" value={from} onChange={e => setFrom(e.target.value)} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="to">Published to</Label>
                <Input id="to" value={to} onChange={e => setTo(e.target.value)} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="days">Closing within days</Label>
                <Input id="days" type="number" min={0} max={365} value={closingDays}
                  onChange={e => setClosingDays(Number(e.target.value))} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="turnover">Annual turnover cap (USD, est.)</Label>
                <Input id="turnover" type="number" min={0} step={1000} value={turnover}
                  onChange={e => setTurnover(Number(e.target.value))} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="rows">Rows per page (keyword search)</Label>
                <Input id="rows" type="number" min={1} max={500} value={rows}
                  onChange={e => setRows(Number(e.target.value))} />
              </div>
              <label className="flex items-center gap-2 self-end pb-2 text-sm font-medium">
                <input type="checkbox" checked={targetOnly} onChange={e => setTargetOnly(e.target.checked)}
                  className="h-4 w-4 accent-primary" />
                Target only: BD + South Asia + Oceania + Africa
              </label>
            </div>
            <div className="flex flex-wrap gap-2 pt-5">
              <Button onClick={runPreset} disabled={loading}>
                {loading ? <Loader2 className="animate-spin" /> : <Play />} Run preset — best 5
              </Button>
              <Button variant="outline" onClick={runSearch} disabled={loading}>
                <Search /> Search keyword
              </Button>
              <Button variant="secondary" asChild>
                <a href={presetCsvUrl}><Download /> Download preset CSV</a>
              </Button>
            </div>
          </CardContent>
        </Card>

        {error && (
          <Card className="border-destructive/40">
            <CardContent className="flex items-center gap-2 pt-6 text-destructive">
              <AlertCircle className="h-5 w-5 shrink-0" /> <span className="text-sm">{error}</span>
            </CardContent>
          </Card>
        )}

        {searched && !loading && tenders.length === 0 && !error && (
          <Card><CardContent className="pt-6 text-sm text-muted-foreground">
            No tenders match right now (target regions · closing ≤ {closingDays} days · ≤ ${turnover.toLocaleString()} est.).
            Widen the days or turnover, then run again.
          </CardContent></Card>
        )}

        {tenders.length > 0 && (
          <section className="space-y-3">
            <div className="flex items-center gap-2">
              <h2 className="font-semibold">Best {tenders.length}</h2>
              <Badge variant="secondary">{meta}</Badge>
            </div>
            {tenders.map((t, i) => {
              const left = daysLeft(t.closing_date);
              const res = resourcesOf(t);
              return (
                <Card key={String(t.id ?? i)} className="hover:shadow-md transition-shadow">
                  <CardContent className="pt-5">
                    <div className="flex flex-wrap items-start gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2 pb-1">
                          {t.country_iso && <Badge>{t.country_iso}</Badge>}
                          {left !== null && (
                            <Badge variant={left <= 3 ? "destructive" : left <= 10 ? "warning" : "secondary"}>
                              <CalendarClock className="mr-1 h-3 w-3" />
                              {left < 0 ? "Expired" : left === 0 ? "Closes today" : `${left}d left · ${t.closing_date}`}
                            </Badge>
                          )}
                          {t.est_value_usd != null && (
                            <Badge variant={t.within_turnover ? "success" : "outline"}>
                              ≈ ${t.est_value_usd.toLocaleString()}{t.within_turnover ? " ✓ ≤ turnover" : ""}
                            </Badge>
                          )}
                        </div>
                        <h3 className="font-semibold leading-snug">{t.title || "Untitled tender"}</h3>
                        <p className="text-sm text-muted-foreground pt-1">
                          {t.purchaser_name ? `${t.purchaser_name} · ` : ""}
                          {t.tender_value ? `${Number(t.tender_value).toLocaleString()} ${t.currency || ""} · ` : ""}
                          Posted {t.posting_date || "—"}
                        </p>
                      </div>
                      <Button variant="outline" size="sm" onClick={() => downloadOne(t)}>
                        <Download /> Download
                      </Button>
                    </div>
                    {res.length > 0 && (
                      <div className="flex flex-wrap gap-2 pt-3">
                        {res.map((r, j) => (
                          <Button key={j} variant="secondary" size="sm" asChild>
                            <a href={normUrl(r.url)} target="_blank" rel="noopener noreferrer">
                              <FileText /> {r.label} <ExternalLink className="opacity-60" />
                            </a>
                          </Button>
                        ))}
                      </div>
                    )}
                  </CardContent>
                </Card>
              );
            })}
          </section>
        )}
      </main>

      <footer className="border-t py-4">
        <p className="text-center text-xs text-muted-foreground">
          Nascenia Tenders · Data by TendersAPI · Values in USD are estimates for turnover matching.
        </p>
      </footer>
    </div>
  );
}
