import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle, CalendarClock, Globe, KeyRound, Lock, LockOpen, LogIn, Plug, Search, Server, ShieldAlert, ShieldCheck, ShieldQuestion, UserCheck, type LucideIcon,
} from "lucide-react";
import { api, ApiError, type EntryAuth, type EntryPointItem, type EntryInventory, type EntrySummary } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Chip, EmptyPanel, ErrorBanner, MicroLabel, Pill, Stat } from "./Bits";

export const ENTRY_GROUPS: { id: string; label: string; icon: LucideIcon }[] = [
  { id: "web_ui", label: "Web pages", icon: Globe },
  { id: "http_api", label: "HTTP APIs", icon: Plug },
  { id: "service", label: "WCF, SignalR, gRPC", icon: Server },
  { id: "background", label: "Background and scheduled", icon: CalendarClock },
  { id: "startup", label: "Startup and pipeline", icon: LogIn },
];
export const ENTRY_KINDS: Record<string, string> = {
  webforms_page: "Web Forms page", razor_page: "Razor Page", blazor_page: "Blazor page", mvc_action: "MVC action", webapi_action: "Web API action",
  minimal_api: "Minimal API", classic_asp_page: "Classic ASP page", asmx_operation: "ASMX web method", page_method: "Page method", http_handler: "HTTP handler", health_check: "Health check",
  wcf_operation: "WCF operation", signalr_hub: "SignalR hub", grpc_service: "gRPC", background_service: "Hosted service", hangfire_job: "Hangfire job",
  quartz_job: "Quartz job", azure_function: "Azure Function", windows_service: "Windows service", webjob: "WebJob", program_main: "Program entry",
  global_asax: "Global.asax", startup: "Startup", http_module: "HTTP module", middleware: "Middleware",
};
const AUTH: Record<string, { label: string; tone: "green" | "amber" | "red" | "neutral" | "violet"; icon: LucideIcon }> = {
  roles: { label: "Roles", tone: "green", icon: UserCheck },
  policy: { label: "Policy", tone: "green", icon: ShieldCheck },
  custom: { label: "Custom auth", tone: "green", icon: ShieldCheck },
  authenticated: { label: "Signed in", tone: "violet", icon: Lock },
  key: { label: "API key", tone: "violet", icon: KeyRound },
  anonymous: { label: "Public (explicit)", tone: "amber", icon: LockOpen },
  open: { label: "No auth found", tone: "red", icon: ShieldAlert },
};
const NETWORK_GROUPS = new Set(["web_ui", "http_api", "service"]);

export function AuthBadge({ auth }: { auth?: EntryAuth | null }) {
  if (!auth) return <span className="text-[12px] text-muted-foreground">n/a</span>;
  const a = AUTH[auth.status] ?? { label: auth.status, tone: "neutral" as const, icon: ShieldQuestion };
  const who = [...auth.roles, ...auth.policies].join(", ");
  return (
    <span className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-1" title={`${auth.source}${auth.detail ? `: ${auth.detail}` : ""}`}>
      <Pill tone={a.tone}><a.icon className="mr-1 inline h-3 w-3 align-[-2px]" aria-hidden />{a.label}</Pill>
      {who && <span className="truncate font-mono text-[11.5px]">{who}</span>}
    </span>
  );
}

function codeLink(slug: string | undefined, e: EntryPointItem): string | null {
  if (!slug) return null;
  if (e.handler && e.type) return `/projects/${slug}?tab=code&type=${encodeURIComponent(e.type)}&member=${encodeURIComponent(e.handler)}`;
  if (e.type) return `/projects/${slug}?tab=code&type=${encodeURIComponent(e.type)}`;
  if (e.view) return `/projects/${slug}?tab=code&view=${encodeURIComponent(e.view)}`;
  return null;
}

/** The inventory itself: summary, filters and a table. Used by the project tab and the analysis report. */
export function EntryTable({ entries, summary, slug, compact }: { entries: EntryPointItem[]; summary?: EntrySummary | null; slug?: string; compact?: boolean }) {
  const [group, setGroup] = useState("");
  const [auth, setAuth] = useState("");
  const [q, setQ] = useState("");
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const e of entries) c[e.group] = (c[e.group] ?? 0) + 1;
    return c;
  }, [entries]);
  const rows = useMemo(() => {
    const f = q.trim().toLowerCase();
    return entries.filter((e) => (!group || e.group === group) && (!auth || (e.auth?.status ?? "n/a") === auth)
      && (!f || `${e.label} ${e.routes.join(" ")} ${e.file ?? ""} ${e.project ?? ""} ${ENTRY_KINDS[e.kind] ?? e.kind}`.toLowerCase().includes(f)));
  }, [entries, group, auth, q]);
  const network = entries.filter((e) => NETWORK_GROUPS.has(e.group));
  const open = network.filter((e) => e.auth?.status === "open").length;
  const csrf = entries.filter((e) => e.csrf === false).length;
  const shown = compact ? rows.slice(0, 80) : rows;

  return (
    <div className="min-w-0 space-y-4">
      {!compact && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Stat label="Ways in" value={entries.length} hint={`${network.length} reachable over HTTP`} />
          <Stat label="Web pages" value={counts.web_ui ?? 0} />
          <Stat label="HTTP APIs" value={(counts.http_api ?? 0) + (counts.service ?? 0)} hint={counts.service ? `${counts.service} WCF/SignalR/gRPC` : undefined} />
          <Stat label="Background" value={counts.background ?? 0} />
          <Stat label="No auth found" value={open} hint="HTTP entry points with no auth in code" />
        </div>
      )}
      {(open > 0 || csrf > 0 || (summary?.globals?.length ?? 0) > 0 || (summary?.notes?.length ?? 0) > 0) && (
        <div className="space-y-1.5 rounded-xl border border-border bg-secondary/40 px-4 py-3 text-[12.5px]">
          {(summary?.globals ?? []).map((g, i) => <div key={i} className="flex items-start gap-2"><ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" aria-hidden />Applies to every {g.scope.replace("_", " ")} endpoint without its own attribute: {g.source}</div>)}
          {(summary?.notes ?? []).map((n, i) => <div key={i} className="text-muted-foreground">{n}</div>)}
          {open > 0 && <div className="flex items-start gap-2"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />
            <span>{open} HTTP entry point{open === 1 ? " has" : "s have"} no authorization in code. That may be intended (public pages) or handled elsewhere (middleware, a gateway), so check before assuming a hole.</span></div>}
          {csrf > 0 && <div className="flex items-start gap-2"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />
            <span>{csrf} MVC action{csrf === 1 ? "" : "s"} accept{csrf === 1 ? "s" : ""} POST without [ValidateAntiForgeryToken].</span></div>}
        </div>
      )}
      <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} className="pl-9" placeholder="Filter by route, handler, file or project" aria-label="Filter entry points" />
        </div>
        <div className="flex flex-wrap gap-1">
          <Chip active={!auth} onClick={() => setAuth("")}>Any auth</Chip>
          {["open", "anonymous", "authenticated", "roles", "policy"].filter((s) => entries.some((e) => e.auth?.status === s)).map((s) => (
            <Chip key={s} active={auth === s} onClick={() => setAuth(auth === s ? "" : s)} count={entries.filter((e) => e.auth?.status === s).length}>{AUTH[s].label}</Chip>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap gap-1">
        <Chip active={!group} onClick={() => setGroup("")} count={entries.length}>All</Chip>
        {ENTRY_GROUPS.filter((g) => counts[g.id]).map((g) => <Chip key={g.id} active={group === g.id} onClick={() => setGroup(group === g.id ? "" : g.id)} count={counts[g.id]}>{g.label}</Chip>)}
      </div>
      <Card className="w-full max-w-full overflow-x-auto p-0">
        <table className="w-full min-w-[640px] table-fixed text-[13px]">
          <colgroup><col className="w-[17%]" /><col className="w-[30%]" /><col className="w-[29%]" /><col className="w-[24%]" /></colgroup>
          <thead className="border-b border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground">
            <tr><th className="px-3 py-2 font-medium">Way in</th><th className="px-3 py-2 font-medium">Route / trigger</th><th className="px-3 py-2 font-medium">Handled by</th><th className="px-3 py-2 font-medium">Auth</th></tr>
          </thead>
          <tbody>
            {shown.map((e, i) => {
              const href = codeLink(slug, e);
              const where = `${e.file ?? ""}${e.line ? `:${e.line}` : ""}`;
              return (
                <tr key={e.id ?? i} className="border-b border-border/60 align-top last:border-0">
                  <td className="px-3 py-2"><div className="font-medium">{ENTRY_KINDS[e.kind] ?? e.kind}</div>{e.project && <div className="truncate font-mono text-[11px] text-muted-foreground" title={e.project}>{e.project}</div>}</td>
                  <td className="px-3 py-2">
                    {e.routes.length > 0 ? e.routes.slice(0, 3).map((r) => (
                      <div key={r} className="break-all font-mono text-[12.5px]">
                        {e.verbs.length > 0 && <span className="mr-1.5 rounded bg-secondary px-1 text-[10.5px] font-bold">{e.verbs.join("|")}</span>}{r}
                      </div>
                    )) : <span className="font-mono text-[12px] text-muted-foreground">{[e.trigger, e.schedule].filter(Boolean).join(" · ") || "—"}</span>}
                    {e.routes.length > 3 && <div className="text-[11px] text-muted-foreground">+{e.routes.length - 3} more routes</div>}
                    {(e.notes ?? []).map((n) => <div key={n} className="text-[11.5px] text-muted-foreground">{n}</div>)}
                  </td>
                  <td className="px-3 py-2">
                    {href ? <Link to={href} className="break-all font-mono text-[12.5px] text-primary hover:underline">{e.label}</Link> : <span className="break-all font-mono text-[12.5px]">{e.label}</span>}
                    <div className="truncate font-mono text-[11px] text-muted-foreground" title={where}>{where}</div>
                  </td>
                  <td className="px-3 py-2">
                    <AuthBadge auth={e.auth} />
                    {e.auth && e.auth.status !== "open" && <div className="truncate text-[11px] text-muted-foreground" title={e.auth.detail}>{e.auth.source}</div>}
                    {e.csrf === false && <div className="text-[11px] text-warning">no anti-forgery token</div>}
                  </td>
                </tr>
              );
            })}
            {shown.length === 0 && <tr><td colSpan={4} className="px-3 py-8 text-center text-muted-foreground">Nothing matches these filters.</td></tr>}
          </tbody>
        </table>
      </Card>
      {compact && rows.length > shown.length && <p className="text-[12px] text-muted-foreground">Showing {shown.length} of {rows.length}. Save the analysis to browse all of them on the project's Entry points tab.</p>}
    </div>
  );
}

export function EntryPoints({ slug }: { slug: string }) {
  const q = useQuery({ queryKey: ["code-entries", slug], queryFn: () => api<EntryInventory>(`/projects/${slug}/code/entries`), retry: false });
  if (q.isLoading) return <div className="space-y-3"><Skeleton className="h-24" /><Skeleton className="h-96" /></div>;
  if (q.isError) {
    if (q.error instanceof ApiError && q.error.status === 404) return <EmptyPanel icon={Plug} title="No code map yet" text="Import this project's code and DevAtlas lists every way into it." />;
    return <ErrorBanner error={q.error} onRetry={() => q.refetch()} />;
  }
  const d = q.data!;
  if (!d.summary) {
    return <EmptyPanel icon={Plug} title="Re-import to see entry points" text="This code map was made before entry points were tracked. Import the code again (Import code) to list every way in." />;
  }
  return (
    <div className="space-y-4">
      <div>
        <MicroLabel>Where does a request come in?</MicroLabel>
        <p className={cn("mt-1 text-[13px] text-muted-foreground")}>
          Every page, endpoint, service operation and job that starts work in {d.name}, with the authorization the code puts on it. Click a handler to open it in the code map.
        </p>
      </div>
      <EntryTable entries={d.entries} summary={d.summary} slug={slug} />
    </div>
  );
}
