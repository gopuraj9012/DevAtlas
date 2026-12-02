import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Database, FunctionSquare, KeyRound, Link2, Search, Table2, Zap, ScrollText, type LucideIcon } from "lucide-react";
import { api, ApiError, type DbObject, type DbSurfaceResponse, type DbSummary } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Chip, EmptyPanel, ErrorBanner, MicroLabel, Pill, Stat } from "./Bits";

const KIND: Record<string, { label: string; plural: string; icon: LucideIcon }> = {
  table: { label: "Table", plural: "Tables", icon: Table2 },
  view: { label: "View", plural: "Views", icon: ScrollText },
  procedure: { label: "Procedure", plural: "Procedures", icon: Zap },
  function: { label: "Function", plural: "Functions", icon: FunctionSquare },
  trigger: { label: "Trigger", plural: "Triggers", icon: Zap },
  table_type: { label: "Table type", plural: "Table types", icon: Table2 },
};
const SOURCE: Record<string, string> = { sql: "SQL script", edmx: "EDMX", ef: "DbContext" };
const ACCESS_TONE = { read: "neutral", write: "orange", exec: "violet" } as const;
type Filter = "" | "used" | "undefined" | "unused";

function memberLink(slug: string | undefined, type: string, member: string) {
  return slug ? `/projects/${slug}?tab=code&type=${encodeURIComponent(type)}&member=${encodeURIComponent(member)}` : null;
}

function ObjectCard({ o, slug, byName, onOpen }: { o: DbObject; slug?: string; byName: Map<string, DbObject>; onOpen: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const K = KIND[o.kind] ?? KIND.table;
  const users = o.used_by ?? [];
  const writes = users.filter((u) => u.kind === "write").length;
  const reads = users.filter((u) => u.kind === "read").length;
  const execs = users.filter((u) => u.kind === "exec").length;
  return (
    <Card className="overflow-hidden">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-secondary/40">
        <K.icon className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="break-all font-mono text-[13.5px] font-semibold">{o.schema !== "dbo" ? `${o.schema}.` : ""}{o.name}</span>
            <Pill>{K.label}</Pill>
            {o.sources.map((s) => <Pill key={s} tone="violet">{SOURCE[s] ?? s}</Pill>)}
            {!o.defined && <Pill tone="amber">not in any script</Pill>}
            {o.kind === "procedure" && o.defined && !users.length && !(o.called_by_procedures?.length) && <Pill tone="red">no callers found</Pill>}
          </div>
          <div className="mt-1 flex flex-wrap gap-x-3 text-[12px] text-muted-foreground">
            {execs > 0 && <span>called from {execs} method{execs === 1 ? "" : "s"}</span>}
            {reads > 0 && <span>read by {reads}</span>}
            {writes > 0 && <span className="text-legacy-foreground">written by {writes}</span>}
            {(o.via_procedures?.length ?? 0) > 0 && <span>used by {o.via_procedures!.length} procedure{o.via_procedures!.length === 1 ? "" : "s"}/views</span>}
            {(o.called_by_procedures?.length ?? 0) > 0 && <span>EXEC'd by {o.called_by_procedures!.join(", ")}</span>}
            {o.file && <span className="font-mono">{o.file}{o.line ? `:${o.line}` : ""}</span>}
          </div>
        </div>
        <ChevronDown className={cn("mt-0.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="grid gap-5 border-t border-border px-4 py-4 lg:grid-cols-2 [&>*]:min-w-0">
          {(o.columns?.length ?? 0) > 0 && (
            <div>
              <MicroLabel className="mb-1.5">Columns</MicroLabel>
              <table className="w-full text-[12.5px]"><tbody>
                {o.columns!.map((c) => {
                  const fk = o.foreign_keys?.find((f) => f.columns.includes(c.name));
                  return (
                    <tr key={c.name} className="border-b border-border/50 last:border-0">
                      <td className="py-1 pr-2 font-mono">{c.pk && <KeyRound className="mr-1 inline h-3 w-3 text-warning" aria-label="primary key" />}{c.name}</td>
                      <td className="py-1 pr-2 font-mono text-muted-foreground">{c.type}{c.nullable === false ? " not null" : ""}{c.identity ? " identity" : ""}</td>
                      <td className="py-1 text-right">{fk && <button type="button" onClick={() => onOpen(fk.table)} className="inline-flex items-center gap-1 font-mono text-[11.5px] text-primary hover:underline"><Link2 className="h-3 w-3" aria-hidden />{fk.table}</button>}</td>
                    </tr>
                  );
                })}
              </tbody></table>
            </div>
          )}
          {(o.parameters?.length ?? 0) > 0 && (
            <div>
              <MicroLabel className="mb-1.5">Parameters</MicroLabel>
              <ul className="space-y-0.5 font-mono text-[12.5px]">{o.parameters!.map((p) => <li key={p.name}>{p.name} <span className="text-muted-foreground">{p.type}{p.direction === "out" ? " OUTPUT" : ""}{p.readonly ? " READONLY" : ""}</span></li>)}</ul>
              {o.returns && <div className="mt-1 text-[12.5px]">Returns <span className="font-mono">{o.returns}</span></div>}
            </div>
          )}
          {((o.reads?.length ?? 0) + (o.writes?.length ?? 0) + (o.execs?.length ?? 0)) > 0 && (
            <div>
              <MicroLabel className="mb-1.5">What it touches</MicroLabel>
              <div className="space-y-1 text-[12.5px]">
                {(["writes", "reads", "execs"] as const).map((k) => (o[k]?.length ?? 0) > 0 && (
                  <div key={k} className="flex flex-wrap items-center gap-1.5">
                    <span className="w-14 text-muted-foreground">{k === "writes" ? "Writes" : k === "reads" ? "Reads" : "Calls"}</span>
                    {o[k]!.map((n) => byName.has(n.toLowerCase())
                      ? <button key={n} type="button" onClick={() => onOpen(n)} className="font-mono text-primary hover:underline">{n}</button>
                      : <span key={n} className="font-mono">{n}</span>)}
                  </div>
                ))}
              </div>
            </div>
          )}
          {(o.via_procedures?.length ?? 0) > 0 && (
            <div>
              <MicroLabel className="mb-1.5">Through procedures and views</MicroLabel>
              <div className="flex flex-wrap gap-1.5 text-[12.5px]">{o.via_procedures!.map((v, i) => (
                <button key={i} type="button" onClick={() => onOpen(v.name)} className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 font-mono hover:border-primary/40">
                  {v.name}<Pill tone={v.access === "write" ? "orange" : "neutral"}>{v.access}</Pill>
                </button>))}</div>
            </div>
          )}
          {(o.entities?.length ?? 0) > 0 && (
            <div>
              <MicroLabel className="mb-1.5">Entity Framework</MicroLabel>
              <ul className="space-y-0.5 text-[12.5px]">{o.entities!.map((e) => (
                <li key={e.context + e.set}><span className="font-mono">{e.context}.{e.set}</span> <span className="text-muted-foreground">→ entity</span>{" "}
                  {e.entity_id && slug ? <Link to={`/projects/${slug}?tab=code&type=${encodeURIComponent(e.entity_id)}`} className="font-mono text-primary hover:underline">{e.entity}</Link> : <span className="font-mono">{e.entity}</span>}</li>))}</ul>
            </div>
          )}
          <div className="lg:col-span-2">
            <MicroLabel className="mb-1.5">Code that uses it {users.length > 0 && <span className="font-normal normal-case text-muted-foreground">({users.length})</span>}</MicroLabel>
            {users.length === 0 ? <p className="text-[12.5px] text-muted-foreground">No direct use found in the C# code{(o.via_procedures?.length ?? 0) > 0 ? "; see the procedures above" : ""}.</p> : (
              <ul className="space-y-1">{users.map((u, i) => {
                const href = u.type && u.member ? memberLink(slug, u.type, u.member) : u.view && slug ? `/projects/${slug}?tab=code&view=${encodeURIComponent(u.view)}` : null;
                return (
                  <li key={i} className="flex flex-wrap items-center gap-2 text-[12.5px]">
                    <Pill tone={ACCESS_TONE[u.kind as keyof typeof ACCESS_TONE] ?? "neutral"}>{u.kind}</Pill>
                    {href ? <Link to={href} className="font-mono text-primary hover:underline">{u.label}</Link> : <span className="font-mono">{u.label}</span>}
                    {u.layer && <span className="text-muted-foreground">{u.layer}</span>}
                    <span className="font-mono text-[11px] text-muted-foreground">{u.via} · {u.file}{u.line ? `:${u.line}` : ""}</span>
                  </li>
                );
              })}</ul>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}

/** Tables, views, procedures and functions with the code that uses them. Used by the project tab and the analysis report. */
export function DbObjects({ objects, summary, contexts, slug, compact }: { objects: DbObject[]; summary?: DbSummary | null; contexts?: DbSurfaceResponse["contexts"]; slug?: string; compact?: boolean }) {
  const [kind, setKind] = useState("");
  const [filter, setFilter] = useState<Filter>("");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(compact ? 40 : 150);
  const [focus, setFocus] = useState<string | null>(null);
  const byName = useMemo(() => new Map(objects.map((o) => [o.name.toLowerCase(), o])), [objects]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const o of objects) c[o.kind] = (c[o.kind] ?? 0) + 1;
    return c;
  }, [objects]);
  const rows = useMemo(() => {
    const f = q.trim().toLowerCase();
    return objects.filter((o) => (!kind || o.kind === kind) && (!focus || o.name.toLowerCase() === focus)
      && (!f || `${o.schema}.${o.name} ${(o.used_by ?? []).map((u) => u.label).join(" ")}`.toLowerCase().includes(f))
      && (filter === "" || (filter === "used" && (o.used_by?.length ?? 0) > 0) || (filter === "undefined" && !o.defined)
        || (filter === "unused" && o.kind === "procedure" && o.defined && !(o.used_by?.length) && !(o.called_by_procedures?.length))));
  }, [objects, kind, filter, q, focus]);
  const open = (name: string) => { setFocus(name.toLowerCase()); setKind(""); setFilter(""); setQ(""); };

  return (
    <div className="min-w-0 space-y-4">
      {!compact && summary && (
        <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Tables" value={summary.tables} hint={summary.views ? `${summary.views} views` : undefined} />
          <Stat label="Procedures" value={summary.procedures} hint={`${summary.procedures_called_from_code} called from code`} />
          <Stat label="Functions" value={summary.functions} hint={summary.triggers ? `${summary.triggers} triggers` : undefined} />
          <Stat label="DbContexts" value={summary.contexts} />
          <Stat label="Code links" value={summary.usages} hint="method → table or procedure" />
          <Stat label="Called, not defined" value={summary.called_not_defined} hint="no script found for it" />
        </div>
      )}
      {summary && summary.databases.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-[12.5px]">
          <span className="text-muted-foreground">Read from:</span>
          {summary.databases.map((d) => <Pill key={d.name} mono><Database className="mr-1 inline h-3 w-3 align-[-2px]" aria-hidden />{d.name} <span className="text-muted-foreground">({d.source === "sqlproj" ? "SQL project" : d.source === "dbcontext" ? "DbContext" : d.source === "edmx" ? "EDMX" : "scripts"})</span></Pill>)}
        </div>
      )}
      <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input value={q} onChange={(e) => { setQ(e.target.value); setFocus(null); }} className="pl-9" placeholder="Find a table, procedure or the method that uses it" aria-label="Filter database objects" />
        </div>
        <div className="flex flex-wrap gap-1">
          <Chip active={filter === "used"} onClick={() => setFilter(filter === "used" ? "" : "used")}>Used by code</Chip>
          <Chip active={filter === "undefined"} onClick={() => setFilter(filter === "undefined" ? "" : "undefined")}>Not in a script</Chip>
          <Chip active={filter === "unused"} onClick={() => setFilter(filter === "unused" ? "" : "unused")}>Procedures with no callers</Chip>
        </div>
      </div>
      <div className="flex flex-wrap gap-1">
        <Chip active={!kind && !focus} onClick={() => { setKind(""); setFocus(null); }} count={objects.length}>All</Chip>
        {Object.keys(KIND).filter((k) => counts[k]).map((k) => <Chip key={k} active={kind === k} onClick={() => { setKind(kind === k ? "" : k); setFocus(null); }} count={counts[k]}>{KIND[k].plural}</Chip>)}
        {focus && <Chip active onClick={() => setFocus(null)}>Showing {focus} ✕</Chip>}
      </div>
      <div className="space-y-2">
        {rows.slice(0, limit).map((o) => <ObjectCard key={o.kind + o.schema + o.name} o={o} slug={slug} byName={byName} onOpen={open} />)}
        {rows.length === 0 && <p className="py-6 text-center text-sm text-muted-foreground">Nothing matches these filters.</p>}
        {rows.length > limit && <Button variant="secondary" onClick={() => setLimit(limit + 150)}>Show more ({rows.length - limit} left)</Button>}
      </div>
      {!compact && (contexts?.length ?? 0) > 0 && (
        <Card className="p-4">
          <MicroLabel className="mb-2">Entity Framework contexts</MicroLabel>
          <div className="grid gap-4 md:grid-cols-2">{contexts!.map((c) => (
            <div key={c.id} className="min-w-0">
              {slug ? <Link to={`/projects/${slug}?tab=code&type=${encodeURIComponent(c.id)}`} className="font-mono text-[13px] font-semibold text-primary hover:underline">{c.name}</Link> : <span className="font-mono text-[13px] font-semibold">{c.name}</span>}
              <span className="ml-2 font-mono text-[11px] text-muted-foreground">{c.file}</span>
              <ul className="mt-1 space-y-0.5 text-[12.5px]">{c.sets.map((s) => (
                <li key={s.name} className="flex flex-wrap gap-x-1.5"><span className="font-mono">{s.name}</span><span className="text-muted-foreground">→</span>
                  <button type="button" onClick={() => open(s.table)} className="font-mono text-primary hover:underline">{s.table}</button>
                  <span className="text-[11px] text-muted-foreground">({s.how})</span></li>))}</ul>
            </div>))}</div>
        </Card>
      )}
    </div>
  );
}

export function DbSurface({ slug }: { slug: string }) {
  const q = useQuery({ queryKey: ["code-database", slug], queryFn: () => api<DbSurfaceResponse>(`/projects/${slug}/code/database`), retry: false });
  if (q.isLoading) return <div className="space-y-3"><Skeleton className="h-24" /><Skeleton className="h-96" /></div>;
  if (q.isError) {
    if (q.error instanceof ApiError && q.error.status === 404) return <EmptyPanel icon={Database} title="No code map yet" text="Import this project's code and DevAtlas extracts its database surface." />;
    return <ErrorBanner error={q.error} onRetry={() => q.refetch()} />;
  }
  const d = q.data!;
  if (!d.summary) return <EmptyPanel icon={Database} title="Re-import to see the database" text="This code map was made before the database surface was extracted. Import the code again (Import code) to list its tables, procedures and the code that uses them." />;
  if (!d.objects.length) return <EmptyPanel icon={Database} title="No database access found" text="No SQL scripts, EDMX models, DbContexts or data-access calls were found in this code." />;
  return (
    <div className="space-y-4">
      <p className="text-[13px] text-muted-foreground">Extracted from the code: .sql scripts and SQL projects, EDMX models, DbContexts, and ADO.NET, Dapper, SqlHelper and EF calls. Open an object to see its columns or parameters and every method that reads, writes or calls it.</p>
      <DbObjects objects={d.objects} summary={d.summary} contexts={d.contexts} slug={slug} />
    </div>
  );
}
