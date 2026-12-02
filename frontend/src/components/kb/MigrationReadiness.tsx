import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { ChevronDown, Download, Gauge, Info } from "lucide-react";
import { api, ApiError, download, type DependencyGraphData, type MigrationProject, type MigrationReport } from "@/lib/api";
import { DependencyGraph } from "./DependencyGraph";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyPanel, ErrorBanner, MicroLabel, Pill } from "./Bits";

const BAND_STYLE: Record<string, { ring: string; text: string; tone: "green" | "amber" | "orange" | "red" | "violet" }> = {
  ready: { ring: "hsl(var(--success))", text: "text-success", tone: "green" },
  moderate: { ring: "hsl(var(--warning))", text: "text-warning", tone: "amber" },
  significant: { ring: "hsl(var(--legacy))", text: "text-legacy-foreground", tone: "orange" },
  rewrite: { ring: "hsl(var(--destructive))", text: "text-destructive", tone: "red" },
  modern: { ring: "hsl(var(--primary))", text: "text-primary", tone: "violet" },
};
const SEV_TONE = { blocker: "red", high: "orange", medium: "amber", low: "neutral" } as const;

function ScoreRing({ score, band, size = 116 }: { score: number; band: string; size?: number }) {
  const r = size / 2 - 9;
  const c = 2 * Math.PI * r;
  const s = BAND_STYLE[band] ?? BAND_STYLE.moderate;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`Readiness ${score} out of 100`} className="shrink-0">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="hsl(var(--border))" strokeWidth="9" />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={s.ring} strokeWidth="9" strokeLinecap="round"
        strokeDasharray={`${(score / 100) * c} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text x="50%" y="48%" textAnchor="middle" dominantBaseline="middle" className="fill-foreground" style={{ fontSize: size / 3.6, fontWeight: 700 }}>{score}</text>
      <text x="50%" y="70%" textAnchor="middle" className="fill-muted-foreground" style={{ fontSize: 11 }}>of 100</text>
    </svg>
  );
}

function ProjectRow({ p }: { p: MigrationProject }) {
  const [open, setOpen] = useState(false);
  const b = BAND_STYLE[p.band.id] ?? BAND_STYLE.moderate;
  return (
    <Card className="overflow-hidden">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="grid w-full grid-cols-[1fr_auto] items-center gap-3 px-4 py-3 text-left hover:bg-secondary/40 md:grid-cols-[minmax(0,2fr)_120px_140px_140px_minmax(0,2fr)_20px]">
        <div className="min-w-0">
          <div className="truncate font-mono text-[13.5px] font-semibold">{p.name}</div>
          <div className="truncate text-[12px] text-muted-foreground">{p.kind} · <span className="font-mono">{p.framework}</span> · {p.lines.toLocaleString()} lines</div>
        </div>
        <div className="hidden md:block">
          <div className="flex items-center gap-2"><span className={cn("w-8 text-right font-mono text-[15px] font-bold", b.text)}>{p.score}</span>
            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary"><div className="h-full rounded-full" style={{ width: `${p.score}%`, background: b.ring }} /></div></div>
        </div>
        <div className="hidden md:block"><Pill tone={b.tone}>{p.band.label}</Pill></div>
        <div className="hidden text-[12.5px] md:block">{p.effort.range[1] ? <><span className="font-bold">{p.effort.size}</span> <span className="text-muted-foreground">{p.effort.range[0]}–{p.effort.range[1]} days</span></> : <span className="text-muted-foreground">{p.effort.label}</span>}</div>
        <div className="hidden min-w-0 flex-wrap gap-1 md:flex">{p.categories.slice(0, 4).map((c) => <Pill key={c} tone="red">{c}</Pill>)}{!p.categories.length && <span className="text-[12px] text-muted-foreground">No blockers or high-impact items</span>}</div>
        <ChevronDown className={cn("h-4 w-4 text-muted-foreground transition-transform", open && "rotate-180")} aria-hidden />
        <div className="col-span-2 flex flex-wrap items-center gap-2 md:hidden">
          <span className={cn("font-mono font-bold", b.text)}>{p.score}</span><Pill tone={b.tone}>{p.band.label}</Pill>
          {p.effort.range[1] > 0 && <span className="text-[12px]">{p.effort.size} · {p.effort.range[0]}–{p.effort.range[1]} days</span>}
        </div>
      </button>
      {open && (
        <div className="border-t border-border px-4 py-3">
          {p.findings.length === 0 ? <p className="text-[13px] text-muted-foreground">Nothing found that blocks .NET 10.</p> : (
            <ul className="space-y-3">{p.findings.map((f, i) => (
              <li key={i} className="grid gap-1 md:grid-cols-[90px_1fr]">
                <div><Pill tone={SEV_TONE[f.severity]}>{f.severity}</Pill></div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-baseline gap-x-2"><span className="text-[13.5px] font-semibold">{f.title}</span>
                    <span className="text-[12px] text-muted-foreground">{f.count} found · about {f.days} day{f.days === 1 ? "" : "s"}</span></div>
                  <p className="text-[13px] text-foreground/85">{f.todo}</p>
                  {f.evidence.length > 0 && (
                    <details className="mt-1 text-[12px]"><summary className="cursor-pointer text-muted-foreground">Where ({f.evidence.length}{f.count > f.evidence.length ? ` of ${f.count}` : ""})</summary>
                      <ul className="mt-1 space-y-0.5">{f.evidence.map((e, j) => (
                        <li key={j} className="break-all font-mono text-[11.5px]"><span className="text-muted-foreground">{e.file}{e.line ? `:${e.line}` : ""}</span> {e.text}</li>))}</ul>
                    </details>
                  )}
                </div>
              </li>))}</ul>
          )}
        </div>
      )}
    </Card>
  );
}

/** Score, effort and per-project blockers. Used by the project tab and the analysis report. */
export function ReadinessView({ report, onPdf, compact, deps }: { report: Pick<MigrationReport, "projects" | "summary">; onPdf?: () => void; compact?: boolean; deps?: DependencyGraphData | null }) {
  const s = report.summary!;
  const b = BAND_STYLE[s.band.id] ?? BAND_STYLE.moderate;
  return (
    <div className="min-w-0 space-y-4">
      <Card className="p-5">
        <div className="flex flex-col gap-5 md:flex-row md:items-center">
          <ScoreRing score={s.score} band={s.band.id} size={compact ? 96 : 116} />
          <div className="grid flex-1 gap-4 sm:grid-cols-3">
            <div><MicroLabel>Readiness for .NET 10</MicroLabel><div className={cn("mt-1 text-xl font-bold", b.text)}>{s.band.label}</div><p className="text-[12.5px] text-muted-foreground">{s.band.meaning}</p></div>
            <div><MicroLabel>Effort</MicroLabel>
              {s.effort ? <><div className="mt-1 text-xl font-bold">{s.effort.size} <span className="text-[15px] font-semibold text-muted-foreground">{s.effort.range[0]}–{s.effort.range[1]} days</span></div>
                <p className="text-[12.5px] text-muted-foreground">{s.effort.label}, about {Math.round(s.effort.days)} person-days</p></> : <div className="mt-1 text-xl font-bold">None</div>}</div>
            <div><MicroLabel>Blockers</MicroLabel><div className="mt-1 text-xl font-bold">{s.blockers}</div>
              <p className="text-[12.5px] text-muted-foreground">{s.legacy_projects} of {s.projects} projects on .NET Framework{s.modern_projects ? `, ${s.modern_projects} already modern` : ""}</p></div>
          </div>
          {onPdf && <Button variant="secondary" onClick={onPdf} className="self-start md:self-center"><Download /> PDF for management</Button>}
        </div>
        {s.top_categories.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-1.5 border-t border-border pt-3 text-[12.5px]">
            <span className="text-muted-foreground">Main blockers:</span>
            {s.top_categories.map(([cat, n]) => <Pill key={cat} tone="red">{cat} · {n} project{n === 1 ? "" : "s"}</Pill>)}
          </div>
        )}
      </Card>
      <div className="space-y-2">{report.projects.map((p) => <ProjectRow key={p.path} p={p} />)}</div>
      {deps?.summary && deps.nodes.length > 1 && <DependencyGraph g={deps} />}
      <details className="rounded-xl border border-border px-4 py-3 text-[12.5px]">
        <summary className="flex cursor-pointer items-center gap-1.5 font-medium"><Info className="h-3.5 w-3.5" aria-hidden />How the score and effort are calculated</summary>
        <div className="mt-2 space-y-1.5 text-muted-foreground">
          <p><span className="font-medium text-foreground">Score.</span> {s.method.score}</p>
          <p><span className="font-medium text-foreground">Bands.</span> {s.method.bands.map((x) => `${x.label} from ${x.from}`).join(" · ")}</p>
          <p><span className="font-medium text-foreground">Effort.</span> {s.method.effort}</p>
          <p><span className="font-medium text-foreground">Effort bands.</span> {s.method.effort_bands.map((x) => `${x.size} = ${x.label}`).join(" · ")}</p>
          <p>{s.method.caveat}</p>
        </div>
      </details>
    </div>
  );
}

export function MigrationReadiness({ slug }: { slug: string }) {
  const q = useQuery({ queryKey: ["code-migration", slug], queryFn: () => api<MigrationReport>(`/projects/${slug}/code/migration`), retry: false });
  const deps = useQuery({ queryKey: ["code-deps", slug], queryFn: () => api<DependencyGraphData>(`/projects/${slug}/code/dependencies`), retry: false });
  if (q.isLoading) return <div className="space-y-3"><Skeleton className="h-40" /><Skeleton className="h-64" /></div>;
  if (q.isError) {
    if (q.error instanceof ApiError && q.error.status === 404) return <EmptyPanel icon={Gauge} title="No code map yet" text="Import this project's code to get a .NET 10 readiness score." />;
    return <ErrorBanner error={q.error} onRetry={() => q.refetch()} />;
  }
  const d = q.data!;
  if (!d.summary) return <EmptyPanel icon={Gauge} title="Re-import to score readiness" text="This code map was made before readiness was calculated. Import the code again (Import code) to get the score, effort band and blockers." />;
  const pdf = async () => {
    try { await download(`/projects/${slug}/code/migration.pdf`, `${d.codebase}-migration-readiness.pdf`); } catch (e) { toast.error(e instanceof Error ? e.message : "Download failed"); }
  };
  return <ReadinessView report={d} onPdf={pdf} deps={deps.data} />;
}
