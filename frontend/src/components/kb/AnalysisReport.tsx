import type { ReactNode } from "react";
import { EntryTable } from "./EntryPoints";
import { DbObjects } from "./DbSurface";
import { ReadinessView } from "./MigrationReadiness";
import { AlertTriangle, FileText, ShieldAlert } from "lucide-react";
import type { AnalysisResult } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { FrameworkBadge, MicroLabel, Pill, Stat, SystemDot } from "./Bits";
import { MethodsBlock } from "./MethodsBlock";

/** Read-only view of an in-memory analysis. Nothing in it has been saved. */
export function AnalysisReport({ r, banner, actions }: { r: AnalysisResult; banner: ReactNode; actions: ReactNode }) {
  const cs = r.code.stats;
  const risks = r.findings.filter((f) => f.risk);
  return (
    <div className="animate-fade-up space-y-5">
      <div className="sticky top-14 z-20 -mx-1 flex flex-col gap-3 rounded-xl border border-warning/30 bg-card/95 px-4 py-3 shadow-soft backdrop-blur sm:flex-row sm:items-center">
        <div className="flex flex-1 items-start gap-2.5 text-sm">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
          <div>{banner}</div>
        </div>
        <div className="flex flex-wrap gap-2">{actions}</div>
      </div>

      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Files" value={r.stats.source_files} hint={`${r.stats.lines.toLocaleString()} lines`} />
        <Stat label="Projects" value={r.stats.projects} />
        <Stat label="Classes" value={cs.types} />
        <Stat label="Methods" value={cs.methods} hint={`${cs.actions} actions`} />
        <Stat label="Views" value={cs.view_files} hint={`${cs.ajax_calls} AJAX calls`} />
        <Stat label="Risk patterns" value={risks.length} />
      </div>
      {r.engine && (
        <p className="text-[12.5px] text-muted-foreground">
          {r.engine === "roslyn"
            ? <>Code read by the <strong className="text-foreground">Roslyn compiler</strong>{cs.di_registrations ? `, with ${cs.di_registrations} dependency-injection registrations` : ""}.</>
            : <>Code read by the built-in parser{r.engine_note ? ` (${r.engine_note})` : ""}.</>}
        </p>
      )}
      {r.truncated && (
        <div className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning/5 px-4 py-3 text-[13px]"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />Some files were skipped because of a size limit; results cover what was read.</div>
      )}

      <div className="grid gap-5 lg:grid-cols-2 [&>*]:min-w-0">
        <Card className="p-5">
          <h2 className="mb-3 text-base font-bold">Projects detected</h2>
          <ul className="divide-y divide-border">
            {r.projects.map((p) => (
              <li key={p.slug} className="flex items-center gap-3 py-2.5">
                <SystemDot system={p.system} label={false} />
                <span className="min-w-0 flex-1 truncate font-medium">{p.name}</span>
                <FrameworkBadge framework={p.framework} system={p.system} />
              </li>
            ))}
          </ul>
        </Card>
        <Card className="p-5">
          <h2 className="mb-3 text-base font-bold">Docs it would create</h2>
          <ul className="space-y-1.5">
            {r.docs_preview.map((d) => <li key={d.title} className="flex items-center gap-2 text-sm"><FileText className="h-4 w-4 text-primary" aria-hidden /><span className="flex-1">{d.title}</span><Pill>{d.section}</Pill></li>)}
          </ul>
        </Card>
      </div>

      <Card className="p-5">
        <h2 className="mb-3 text-base font-bold">Signals found in the code</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] text-left text-sm">
            <thead><tr className="micro-label border-b border-border"><th className="py-2 pr-4 font-semibold">Signal</th><th className="w-20 py-2 pr-4 font-semibold">Count</th><th className="py-2 font-semibold">Example</th></tr></thead>
            <tbody>
              {r.findings.map((f) => (
                <tr key={f.key} className="border-b border-border last:border-0">
                  <td className={cn("py-2 pr-4", f.risk && "text-destructive")}>{f.risk && <AlertTriangle className="mr-1.5 inline h-3.5 w-3.5" aria-label="Risk" />}{f.label.replace("RISK · ", "")}</td>
                  <td className="py-2 pr-4">{f.count}</td>
                  <td className="break-all py-2 font-mono text-[12px] text-muted-foreground">{f.examples[0]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {r.code.migration?.summary && (
        <div>
          <h2 className="mb-2 text-base font-bold">Readiness for .NET 10</h2>
          <ReadinessView report={r.code.migration} compact deps={r.code.deps} />
        </div>
      )}

      {(r.code.db_objects?.length ?? 0) > 0 && (
        <Card className="p-5">
          <h2 className="mb-1 text-base font-bold">Database surface <span className="font-mono text-sm font-normal text-muted-foreground">{r.code.db_objects!.length}</span></h2>
          <p className="mb-3 text-[12.5px] text-muted-foreground">Tables, views, procedures and functions found in scripts, EDMX and DbContexts, and the methods that read, write or call them.</p>
          <DbObjects objects={r.code.db_objects!} summary={r.code.db_summary} compact />
        </Card>
      )}

      {(r.code.entries?.length ?? 0) > 0 && (
        <Card className="p-5">
          <h2 className="mb-1 text-base font-bold">Entry points <span className="font-mono text-sm font-normal text-muted-foreground">{r.code.entries!.length}</span></h2>
          <p className="mb-3 text-[12.5px] text-muted-foreground">Every way into the code: pages, endpoints, services and jobs, with the authorization the code puts on each.</p>
          <EntryTable entries={r.code.entries!} summary={r.code.entry_summary} compact />
        </Card>
      )}

      <Card className="p-5">
        <h2 className="mb-3 text-base font-bold">Classes and interfaces <span className="font-mono text-sm font-normal text-muted-foreground">{r.code.classes.length}</span></h2>
        <div className="max-h-[420px] overflow-auto">
          <table className="w-full min-w-[720px] text-left text-sm">
            <thead className="sticky top-0 bg-card"><tr className="micro-label border-b border-border"><th className="py-2 pr-3 font-semibold">Type</th><th className="py-2 pr-3 font-semibold">Layer</th><th className="py-2 pr-3 font-semibold">Inherits</th><th className="py-2 pr-3 font-semibold">Dependencies</th><th className="py-2 pr-3 font-semibold">Used by</th><th className="py-2 font-semibold">Methods</th></tr></thead>
            <tbody>
              {r.code.classes.map((c) => (
                <tr key={c.id} className="border-b border-border/60 align-top last:border-0">
                  <td className="py-2 pr-3"><div className="font-mono text-[12.5px] font-semibold">{c.name}</div><div className="font-mono text-[11px] text-muted-foreground">{c.file.split("/").pop()}</div></td>
                  <td className="py-2 pr-3"><Pill tone="violet">{c.layer}</Pill></td>
                  <td className="py-2 pr-3 font-mono text-[12px] text-muted-foreground">{c.bases.join(", ") || "-"}</td>
                  <td className="py-2 pr-3 font-mono text-[12px]">{c.dependencies.join(", ") || "-"}</td>
                  <td className="py-2 pr-3 font-mono text-[12px]">{c.used_by.slice(0, 6).join(", ") || "-"}</td>
                  <td className="py-2 font-mono text-[12px]">{c.methods}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <section>
        <h2 className="text-xl font-bold tracking-tight">Methods <span className="font-mono text-base font-normal text-muted-foreground">{cs.methods}</span></h2>
        <MethodsBlock block={r.code.methods_block} />
      </section>

      {r.code.views.length > 0 && (
        <Card className="p-5">
          <h2 className="mb-3 text-base font-bold">Views, pages and scripts <span className="font-mono text-sm font-normal text-muted-foreground">{r.code.views.length}</span></h2>
          <ul className="divide-y divide-border">
            {r.code.views.map((v) => (
              <li key={v.path} className="py-2.5">
                <div className="flex flex-wrap items-center gap-2"><span className="break-all font-mono text-[12.5px] font-semibold">{v.path}</span><Pill>{v.kind.replace(/_/g, " ")}</Pill>
                  {v.layout && <span className="text-[12px] text-muted-foreground">layout {v.layout.split("/").pop()}</span>}</div>
                {v.rendered_by.length > 0 && <div className="mt-1 text-[12.5px]"><MicroLabel className="mr-1.5 inline">Rendered by</MicroLabel><span className="font-mono">{v.rendered_by.join(", ")}</span></div>}
                {(v.links.length > 0 || v.events.length > 0) && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {v.links.slice(0, 12).map((l, i) => <span key={i} className="rounded-md bg-secondary px-1.5 py-0.5 font-mono text-[11.5px]">{l.kind.replace(/_/g, " ")} {l.what} → {l.targets.join(", ") || "unmatched"}</span>)}
                    {v.events.map((e, i) => <span key={`e${i}`} className="rounded-md bg-accent px-1.5 py-0.5 font-mono text-[11.5px]">{e.control} {e.event} → {e.handler}</span>)}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
