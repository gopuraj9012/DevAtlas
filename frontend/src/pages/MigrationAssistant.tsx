import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CheckCircle2, CircleAlert, ClipboardList, Gauge, Plus, Route, Trash2, Wrench } from "lucide-react";
import { api, type MigrationItem, type MigrationPlan, type MigrationPortfolio, type MigrationStatus } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn, timeAgo } from "@/lib/utils";
import { AppShell } from "@/components/shell/AppShell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input, Label, Select } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EmptyPanel, ErrorBanner, ListSkeleton, MicroLabel, PageHeader, Pill, Stat } from "@/components/kb/Bits";

const BAND_TONE: Record<string, "green" | "amber" | "orange" | "red" | "violet"> = { ready: "green", moderate: "amber", significant: "orange", rewrite: "red", modern: "violet" };
const ITEM_STATUS: { id: MigrationItem["status"]; label: string }[] = [
  { id: "todo", label: "To do" }, { id: "in_progress", label: "In progress" }, { id: "in_review", label: "In review" },
  { id: "done", label: "Done" }, { id: "blocked", label: "Blocked" }, { id: "wont_do", label: "Won't do" },
];
const PLAN_STATUS: MigrationPlan["status"][] = ["draft", "active", "paused", "done"];

function Check({ ok, label, detail }: { ok: boolean; label: string; detail?: string }) {
  return (
    <li className="flex items-start gap-2 text-[13px]">
      {ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden /> : <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />}
      <span><span className="font-medium">{label}</span>{detail && <span className="break-all font-mono text-[12px] text-muted-foreground"> {detail}</span>}</span>
    </li>
  );
}

function WorkspaceCard({ s }: { s: MigrationStatus }) {
  const t = s.tools;
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <Wrench className="h-4 w-4 text-primary" aria-hidden />
        <h2 className="font-semibold">This machine</h2>
        {s.ready ? <Pill tone="green">Ready to run migrations</Pill> : <Pill tone="amber">{s.issues.length || "Some"} thing{s.issues.length === 1 ? "" : "s"} to set up</Pill>}
        <span className="ml-auto text-[12px] text-muted-foreground">Target: .NET 10 (LTS)</span>
      </div>
      <ul className="mt-3 grid gap-1.5 md:grid-cols-2">
        {s.local_roots !== undefined && <Check ok={s.local_roots.length > 0} label="Allowed source folders" detail={s.local_roots.join("; ") || "not set"} />}
        {s.workspace && <Check ok={s.workspace.writable} label="Migration workspace" detail={s.workspace.path} />}
        <Check ok={!!t.git} label="git" detail={typeof t.git === "string" ? t.git : undefined} />
        <Check ok={!!t.net10_sdk} label=".NET 10 SDK" detail={Array.isArray(t.dotnet_sdks) ? t.dotnet_sdks.join(", ") : undefined} />
        <Check ok={!!t.analyzer} label="Roslyn analyzer built" />
      </ul>
      {s.issues.length > 0 && <ul className="mt-3 list-disc space-y-0.5 pl-5 text-[12.5px] text-muted-foreground">{s.issues.map((i) => <li key={i}>{i}</li>)}</ul>}
      <p className="mt-3 text-[12px] text-muted-foreground">Checked only, nothing is changed. Branches, builds and pull requests start in phase 2.</p>
    </Card>
  );
}

function Portfolio({ canEdit, onPlan }: { canEdit: boolean; onPlan: (id: string) => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["migration", "portfolio"], queryFn: () => api<MigrationPortfolio>("/migration/portfolio") });
  const create = useMutation({
    mutationFn: (project: string) => api<MigrationPlan>("/migration/plans", { body: { project } }),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success(`Plan created: ${p.name}`); onPlan(p.id); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not create the plan"),
  });
  if (q.isLoading) return <ListSkeleton rows={4} />;
  if (q.isError) return <ErrorBanner error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data!;
  if (!d.codebases.length) return <EmptyPanel icon={Gauge} title="No codebases mapped yet" text="Analyse and save a codebase first (Analyse codebase). Each one appears here with its .NET 10 readiness." action={<Link to="/ingest"><Button>Analyse a codebase</Button></Link>} />;
  const s = d.summary;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Codebases" value={s.codebases} hint={`${s.scored} scored for .NET 10`} />
        <Stat label=".NET Framework projects" value={s.legacy_projects} />
        <Stat label="Blockers" value={s.blockers} />
        <Stat label="Effort, all codebases" value={s.effort_days[1] ? `${s.effort_days[0]}–${s.effort_days[1]} d` : "–"} hint="person-days, planning estimate" />
      </div>
      <Card className="overflow-x-auto p-0">
        <table className="w-full min-w-[720px] text-[13px]">
          <thead className="border-b border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground">
            <tr><th className="px-3 py-2 font-medium">Codebase</th><th className="px-3 py-2 font-medium">Readiness</th><th className="px-3 py-2 font-medium">Effort</th><th className="px-3 py-2 font-medium">Blockers</th><th className="px-3 py-2 font-medium">Kinds</th><th className="px-3 py-2 font-medium">Plan</th></tr>
          </thead>
          <tbody>{d.codebases.map((r) => (
            <tr key={r.codebase} className="border-b border-border/60 align-top last:border-0">
              <td className="px-3 py-2">
                {r.project ? <Link to={`/projects/${r.project}?tab=readiness`} className="font-medium text-primary hover:underline">{r.name}</Link> : <span className="font-medium">{r.name}</span>}
                <div className="text-[11.5px] text-muted-foreground">mapped {r.mapped_at ? timeAgo(r.mapped_at) : "?"} · {r.engine === "roslyn" ? "Roslyn" : "built-in parser"}</div>
              </td>
              <td className="px-3 py-2">{r.scored && r.band ? <span className="inline-flex items-center gap-1.5"><span className="font-mono font-bold">{r.score}</span><Pill tone={BAND_TONE[r.band.id] ?? "neutral"}>{r.band.label}</Pill></span> : <span className="text-[12px] text-muted-foreground">re-import to score</span>}</td>
              <td className="px-3 py-2">{r.effort ? <><span className="font-bold">{r.effort.size}</span> <span className="text-muted-foreground">{r.effort.range[0]}–{r.effort.range[1]} d</span></> : "–"}</td>
              <td className="px-3 py-2">{r.blockers ?? "–"}</td>
              <td className="px-3 py-2 text-[12px]">{r.kinds.join(", ") || "–"}</td>
              <td className="px-3 py-2">
                {r.plan ? <button type="button" onClick={() => onPlan(r.plan!.id)} className="text-left text-primary hover:underline">{r.plan.name} <Pill>{r.plan.status}</Pill></button>
                  : canEdit && r.project && r.scored ? <Button size="sm" variant="secondary" loading={create.isPending && create.variables === r.project} onClick={() => create.mutate(r.project!)}><Plus /> Create plan</Button>
                  : <span className="text-[12px] text-muted-foreground">none</span>}
              </td>
            </tr>))}</tbody>
        </table>
      </Card>
    </div>
  );
}

function Plans({ canEdit, selected, onSelect }: { canEdit: boolean; selected: string | null; onSelect: (id: string) => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["migration", "plans"], queryFn: () => api<MigrationPlan[]>("/migration/plans") });
  const [deleting, setDeleting] = useState<MigrationPlan | null>(null);
  const patch = useMutation({
    mutationFn: ({ id, status }: { id: string; status: MigrationPlan["status"] }) => api<MigrationPlan>(`/migration/plans/${id}`, { method: "PATCH", body: { status } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["migration"] }),
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not update the plan"),
  });
  const del = useMutation({
    mutationFn: (id: string) => api(`/migration/plans/${id}`, { method: "DELETE" }),
    onSuccess: () => { setDeleting(null); qc.invalidateQueries({ queryKey: ["migration"] }); toast.success("Plan deleted"); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not delete the plan"),
  });
  if (q.isLoading) return <ListSkeleton rows={3} />;
  if (q.isError) return <ErrorBanner error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data!.length) return <EmptyPanel icon={Route} title="No migration plans yet" text="Create one from the Portfolio tab. From phase 1 a plan is filled with waves and work items automatically." />;
  return (
    <div className="space-y-3">
      {q.data!.map((p) => (
        <Card key={p.id} className={cn("p-4", selected === p.id && "border-primary")}>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => onSelect(p.id)} className="text-left font-semibold text-primary hover:underline">{p.name}</button>
            <Pill mono>{p.target_framework}</Pill>
            {canEdit ? (
              <Select aria-label="Plan status" value={p.status} onChange={(e) => patch.mutate({ id: p.id, status: e.target.value as MigrationPlan["status"] })} className="h-8 w-[120px] text-[13px]">
                {PLAN_STATUS.map((s) => <option key={s} value={s}>{s}</option>)}
              </Select>
            ) : <Pill>{p.status}</Pill>}
            {canEdit && <Button size="icon-sm" variant="ghost" aria-label={`Delete ${p.name}`} className="ml-auto" onClick={() => setDeleting(p)}><Trash2 /></Button>}
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-muted-foreground">
            {p.baseline && <span>Baseline: <span className="font-medium text-foreground">{p.baseline.score}</span> ({p.baseline.band}), {p.baseline.blockers} blockers{p.baseline.effort ? `, ${p.baseline.effort.size} ${p.baseline.effort.range[0]}–${p.baseline.effort.range[1]} d` : ""}</span>}
            <span>{p.counts.items} work items, {p.counts.done} done</span>
            <span>{p.counts.runs} runs · {p.counts.parity} parity checks</span>
            <span>created {p.created_at ? timeAgo(p.created_at) : ""} by {p.created_by}</span>
          </div>
        </Card>
      ))}
      <Dialog open={!!deleting} onOpenChange={(o) => !o && setDeleting(null)}>
        <DialogContent title={`Delete ${deleting?.name ?? "this plan"}?`} description="This permanently removes the plan, its work items, runs and parity results. The code map and readiness are not touched.">
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDeleting(null)}>Cancel</Button>
            <Button variant="destructive" loading={del.isPending} onClick={() => deleting && del.mutate(deleting.id)}><Trash2 /> Delete plan</Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function WorkItems({ canEdit, planId, onPick }: { canEdit: boolean; planId: string | null; onPick: (id: string) => void }) {
  const qc = useQueryClient();
  const plans = useQuery({ queryKey: ["migration", "plans"], queryFn: () => api<MigrationPlan[]>("/migration/plans") });
  const id = planId ?? plans.data?.[0]?.id ?? null;
  const items = useQuery({ queryKey: ["migration", "items", id], queryFn: () => api<MigrationItem[]>(`/migration/plans/${id}/items`), enabled: !!id });
  const [title, setTitle] = useState("");
  const [wave, setWave] = useState(1);
  const [days, setDays] = useState("");
  const add = useMutation({
    mutationFn: () => api<MigrationItem>(`/migration/plans/${id}/items`, { body: { title: title.trim(), wave, estimate_days: days ? Number(days) : null } }),
    onSuccess: () => { setTitle(""); setDays(""); qc.invalidateQueries({ queryKey: ["migration"] }); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not add the item"),
  });
  const setStatus = useMutation({
    mutationFn: ({ item, status }: { item: string; status: MigrationItem["status"] }) => api<MigrationItem>(`/migration/items/${item}`, { method: "PATCH", body: { status } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["migration"] }),
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not update the item"),
  });
  if (plans.isLoading) return <ListSkeleton rows={3} />;
  if (!id) return <EmptyPanel icon={ClipboardList} title="No plan selected" text="Create a plan from the Portfolio tab first." />;
  const submit = (e: FormEvent) => { e.preventDefault(); if (title.trim().length >= 3) add.mutate(); };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Label htmlFor="item-plan" className="mb-0">Plan</Label>
        <Select id="item-plan" value={id} onChange={(e) => onPick(e.target.value)} className="h-9 w-[320px]">
          {(plans.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      </div>
      {canEdit && (
        <form onSubmit={submit} className="grid gap-2 rounded-xl border border-border p-3 md:grid-cols-[1fr_100px_120px_auto] md:items-end">
          <div><Label htmlFor="item-title">New work item</Label><Input id="item-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Port OrdersController to .NET 10" /></div>
          <div><Label htmlFor="item-wave">Wave</Label><Input id="item-wave" type="number" min={0} max={99} value={wave} onChange={(e) => setWave(Number(e.target.value) || 0)} /></div>
          <div><Label htmlFor="item-days">Estimate (days)</Label><Input id="item-days" type="number" min={0} step={0.5} value={days} onChange={(e) => setDays(e.target.value)} /></div>
          <Button type="submit" disabled={title.trim().length < 3} loading={add.isPending}><Plus /> Add</Button>
        </form>
      )}
      {items.isError && <ErrorBanner error={items.error} onRetry={() => items.refetch()} />}
      {items.data && items.data.length === 0 && <p className="text-[13px] text-muted-foreground">No work items yet. Phase 1 creates one per entry point automatically; until then add them by hand.</p>}
      {items.data && items.data.length > 0 && (
        <Card className="overflow-x-auto p-0">
          <table className="w-full min-w-[620px] text-[13px]">
            <thead className="border-b border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground">
              <tr><th className="px-3 py-2 font-medium">Wave</th><th className="px-3 py-2 font-medium">Work item</th><th className="px-3 py-2 font-medium">Estimate</th><th className="px-3 py-2 font-medium">Status</th></tr>
            </thead>
            <tbody>{items.data.map((i) => (
              <tr key={i.id} className="border-b border-border/60 last:border-0">
                <td className="px-3 py-2 font-mono">{i.wave}</td>
                <td className="px-3 py-2"><div className="font-medium">{i.title}</div><div className="text-[11.5px] text-muted-foreground">{i.kind.replace("_", " ")}{i.strategy !== "undecided" ? ` · ${i.strategy.replace("_", " ")}` : ""}{i.pr_url ? " · PR linked" : ""}</div></td>
                <td className="px-3 py-2">{i.estimate_days != null ? `${i.estimate_days} d` : "–"}</td>
                <td className="px-3 py-2">
                  {canEdit ? (
                    <Select aria-label={`Status of ${i.title}`} value={i.status} onChange={(e) => setStatus.mutate({ item: i.id, status: e.target.value as MigrationItem["status"] })} className="h-8 w-[140px] text-[13px]">
                      {ITEM_STATUS.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                    </Select>
                  ) : <Pill>{ITEM_STATUS.find((s) => s.id === i.status)?.label ?? i.status}</Pill>}
                </td>
              </tr>))}</tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

export default function MigrationAssistant() {
  const { user } = useAuth();
  const canEdit = user?.role === "maintainer" || user?.role === "owner";
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "portfolio";
  const plan = params.get("plan");
  const go = (t: string, p?: string | null) => setParams((prev) => { prev.set("tab", t); if (p) prev.set("plan", p); return prev; }, { replace: true });
  const status = useQuery({ queryKey: ["migration", "status"], queryFn: () => api<MigrationStatus>("/migration/status") });
  return (
    <AppShell>
      <PageHeader eyebrow="Legacy .NET to .NET 10" title="Migration assistant"
        description="Plan the move of each legacy codebase to .NET 10: readiness across the portfolio, a plan per codebase, and work items per wave. Conversion, pull requests and parity checks arrive in the next phases." />
      {status.isError && <ErrorBanner error={status.error} onRetry={() => status.refetch()} />}
      {status.data && !status.data.enabled ? (
        <EmptyPanel icon={Route} title="The Migration Assistant is turned off" text={user?.role === "owner" ? "Switch it on in Admin → Settings." : "An owner can switch it on in Admin → Settings."} />
      ) : (
        <div className="space-y-6">
          {status.data && canEdit && <WorkspaceCard s={status.data} />}
          <Tabs value={tab} onValueChange={(t) => go(t)}>
            <TabsList>
              <TabsTrigger value="portfolio">Portfolio</TabsTrigger>
              <TabsTrigger value="plans">Plans</TabsTrigger>
              <TabsTrigger value="items">Work items</TabsTrigger>
            </TabsList>
            <TabsContent value="portfolio" className="pt-5"><Portfolio canEdit={canEdit} onPlan={(id) => go("items", id)} /></TabsContent>
            <TabsContent value="plans" className="pt-5"><Plans canEdit={canEdit} selected={plan} onSelect={(id) => go("items", id)} /></TabsContent>
            <TabsContent value="items" className="pt-5"><WorkItems canEdit={canEdit} planId={plan} onPick={(id) => go("items", id)} /></TabsContent>
          </Tabs>
          <MicroLabel className="block text-center">Phase 0 of the plan: foundations</MicroLabel>
        </div>
      )}
    </AppShell>
  );
}
