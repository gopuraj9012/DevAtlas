import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CheckCircle2, CircleAlert, ClipboardList, Download, FolderGit2, Gauge, Plus, Route, Sparkles, Trash2, Wrench } from "lucide-react";
import { api, download, type DependencyGraphData, type MigrationItem, type MigrationPlan, type MigrationPortfolio, type MigrationStatus } from "@/lib/api";
import { DependencyGraph } from "@/components/kb/DependencyGraph";
import { MigrationRuns } from "@/components/kb/MigrationRuns";
import { ParityRecordings } from "@/components/kb/ParityRecordings";
import { ParityReplays } from "@/components/kb/ParityReplays";
import { ParityGateway } from "@/components/kb/ParityGateway";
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

const STRATEGY: Record<string, { label: string; tone: "green" | "amber" | "red" | "violet" | "neutral" }> = {
  in_place: { label: "In place", tone: "green" }, strangler: { label: "Strangler", tone: "amber" }, rebuild: { label: "Rebuild", tone: "red" },
  done: { label: "Already modern", tone: "violet" }, undecided: { label: "Undecided", tone: "neutral" },
};
const KIND_LABEL: Record<string, string> = { entry_point: "Entry point", project_prep: "Prepare", project_convert: "Convert", manual: "Manual", build_fix: "Build fix" };
const STATUS_TONE: Record<string, "green" | "amber" | "red" | "violet" | "neutral"> = { todo: "neutral", in_progress: "amber", in_review: "violet", done: "green", blocked: "red", wont_do: "neutral" };

function ItemDialog({ item, canEdit, onClose }: { item: MigrationItem | null; canEdit: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [owner, setOwner] = useState("");
  const [actual, setActual] = useState("");
  const [pr, setPr] = useState("");
  const [notes, setNotes] = useState("");
  const [loaded, setLoaded] = useState<string | null>(null);
  if (item && loaded !== item.id) {
    setLoaded(item.id); setOwner(item.owner ?? ""); setActual(item.actual_days != null ? String(item.actual_days) : ""); setPr(item.pr_url ?? ""); setNotes(item.notes ?? "");
  }
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<MigrationItem>(`/migration/items/${item!.id}`, { method: "PATCH", body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success("Work item saved"); onClose(); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not save"),
  });
  const d = item?.detail ?? {};
  return (
    <Dialog open={!!item} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={item?.title ?? ""} description={item ? `${KIND_LABEL[item.kind] ?? item.kind} · wave ${item.wave} · ${STRATEGY[item.strategy]?.label ?? item.strategy}${item.estimate_days != null ? ` · about ${item.estimate_days} days` : ""}` : ""}>
        {item && (
          <div className="space-y-3 text-[13px]">
            <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-[120px_1fr]">
              {d.route && <><dt className="text-muted-foreground">Route</dt><dd className="font-mono">{(d.verbs ?? []).join(" ")} {d.route}</dd></>}
              {d.auth && <><dt className="text-muted-foreground">Auth today</dt><dd>{d.auth}{d.auth_source ? ` (${d.auth_source})` : ""}</dd></>}
              {d.file && <><dt className="text-muted-foreground">Where</dt><dd className="break-all font-mono text-[12px]">{d.file}{d.line ? `:${d.line}` : ""}</dd></>}
              {(d.touches?.length ?? 0) > 0 && <><dt className="text-muted-foreground">Database</dt><dd>{d.touches!.join(", ")}</dd></>}
              {d.target && <><dt className="text-muted-foreground">Target</dt><dd>{d.target}</dd></>}
              {item.issue_url && <><dt className="text-muted-foreground">Issue</dt><dd><a href={item.issue_url} target="_blank" rel="noreferrer" className="text-primary hover:underline">{item.issue_url}</a></dd></>}
            </dl>
            {(d.prerequisites?.length ?? 0) > 0 && <div><MicroLabel>Prerequisites</MicroLabel><ul className="mt-1 list-disc pl-5">{d.prerequisites!.map((x) => <li key={x}>{x}</li>)}</ul></div>}
            {(d.reasons?.length ?? 0) > 0 && <div><MicroLabel>Why this strategy</MicroLabel><ul className="mt-1 list-disc pl-5 text-muted-foreground">{d.reasons!.map((x) => <li key={x}>{x}</li>)}</ul></div>}
            {canEdit && (
              <form className="grid gap-2 border-t border-border pt-3 sm:grid-cols-2" onSubmit={(e) => {
                e.preventDefault();
                save.mutate({ owner: owner.trim() || null, actual_days: actual ? Number(actual) : null, pr_url: pr.trim() || null, notes: notes.trim() || null });
              }}>
                <div><Label htmlFor="it-owner">Owner</Label><Input id="it-owner" value={owner} onChange={(e) => setOwner(e.target.value)} /></div>
                <div><Label htmlFor="it-actual">Actual days</Label><Input id="it-actual" type="number" min={0} step={0.5} value={actual} onChange={(e) => setActual(e.target.value)} /></div>
                <div className="sm:col-span-2"><Label htmlFor="it-pr">Pull request</Label><Input id="it-pr" value={pr} onChange={(e) => setPr(e.target.value)} placeholder="https://github.com/…/pull/12" /></div>
                <div className="sm:col-span-2"><Label htmlFor="it-notes">Notes</Label><Input id="it-notes" value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
                <div className="flex justify-end gap-2 sm:col-span-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={save.isPending}>Save</Button></div>
              </form>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

const TRACKERS = {
  github: { label: "GitHub issues", items: "issues", env: "GITHUB_TOKEN (Issues: write)", flag: "github" },
  jira: { label: "Jira", items: "Jira issues", env: "JIRA_URL and JIRA_EMAIL + JIRA_API_TOKEN (Cloud) or JIRA_TOKEN (Data Center)", flag: "jira" },
  "azure-boards": { label: "Azure Boards", items: "work items", env: "AZURE_DEVOPS_TOKEN (Work Items: read & write)", flag: "azure_devops" },
} as const;

function PlanView({ canEdit, planId, onPick }: { canEdit: boolean; planId: string | null; onPick: (id: string) => void }) {
  const qc = useQueryClient();
  const plans = useQuery({ queryKey: ["migration", "plans"], queryFn: () => api<MigrationPlan[]>("/migration/plans") });
  const id = planId ?? plans.data?.[0]?.id ?? null;
  const plan = useQuery({ queryKey: ["migration", "plan", id], queryFn: () => api<MigrationPlan>(`/migration/plans/${id}`), enabled: !!id });
  const items = useQuery({ queryKey: ["migration", "items", id], queryFn: () => api<MigrationItem[]>(`/migration/plans/${id}/items`), enabled: !!id });
  const deps = useQuery({ queryKey: ["code-deps", plan.data?.project], queryFn: () => api<DependencyGraphData>(`/projects/${plan.data!.project}/code/dependencies`), enabled: !!plan.data?.project, retry: false });
  const [open, setOpen] = useState<MigrationItem | null>(null);
  const [confirmRegen, setConfirmRegen] = useState(false);
  const [gh, setGh] = useState(false);
  const [tracker, setTracker] = useState<"github" | "jira" | "azure-boards">("github");
  const [repo, setRepo] = useState("");
  const [jiraKey, setJiraKey] = useState("");
  const [jiraType, setJiraType] = useState("Task");
  const [azOrg, setAzOrg] = useState("");
  const [azProject, setAzProject] = useState("");
  const [azType, setAzType] = useState("Task");
  const integrations = useQuery({ queryKey: ["migration", "integrations"], queryFn: () => api<{ github: boolean; jira: boolean; azure_devops: boolean }>("/migration/integrations"), enabled: gh });
  const [waveFilter, setWaveFilter] = useState("");
  const [title, setTitle] = useState("");
  const [wave, setWave] = useState(1);
  const [days, setDays] = useState("");
  const invalidate = () => qc.invalidateQueries({ queryKey: ["migration"] });
  const gen = useMutation({
    mutationFn: (replace: boolean) => api<MigrationPlan & { created: number; kept: number }>(`/migration/plans/${id}/generate`, { body: { replace } }),
    onSuccess: (r) => { setConfirmRegen(false); invalidate(); toast.success(`Plan generated: ${r.created} work items${r.kept ? `, ${r.kept} started items kept` : ""}`); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not generate the plan"),
  });
  const override = useMutation({
    mutationFn: (b: { path: string; strategy: string }) => api<MigrationPlan>(`/migration/plans/${id}/strategies`, { method: "PUT", body: b }),
    onSuccess: () => { invalidate(); toast.success("Strategy changed. Regenerate the plan to apply it to work items."); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not change the strategy"),
  });
  const setStatus = useMutation({
    mutationFn: ({ item, status }: { item: string; status: MigrationItem["status"] }) => api<MigrationItem>(`/migration/items/${item}`, { method: "PATCH", body: { status } }),
    onSuccess: invalidate,
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not update the item"),
  });
  const exportGh = useMutation({
    mutationFn: () => api<{ created: number; skipped: number; error: string | null }>(`/migration/plans/${id}/export/${tracker}`, {
      body: tracker === "github" ? { repo: repo.trim() } : tracker === "jira" ? { project_key: jiraKey.trim(), issue_type: jiraType.trim() }
        : { organization: azOrg.trim(), project: azProject.trim(), work_item_type: azType.trim() } }),
    onSuccess: (r) => { setGh(false); invalidate(); const what = TRACKERS[tracker].items; if (r.error) toast.error(`${r.created} ${what} created, then: ${r.error}`); else toast.success(`${r.created} ${what} created`); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Export failed"),
  });
  const add = useMutation({
    mutationFn: () => api<MigrationItem>(`/migration/plans/${id}/items`, { body: { title: title.trim(), wave, estimate_days: days ? Number(days) : null } }),
    onSuccess: () => { setTitle(""); setDays(""); invalidate(); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not add the item"),
  });
  const exportReady = tracker === "github" ? /^[\w.-]+\/[\w.-]+$/.test(repo.trim()) : tracker === "jira" ? /^[A-Z][A-Z0-9_]*$/.test(jiraKey.trim()) && !!jiraType.trim()
    : !!azOrg.trim() && !!azProject.trim() && !!azType.trim();
  if (plans.isLoading) return <ListSkeleton rows={3} />;
  if (!id) return <EmptyPanel icon={ClipboardList} title="No plan selected" text="Create a plan from the Portfolio tab first." />;
  if (plan.isError) return <ErrorBanner error={plan.error} onRetry={() => plan.refetch()} />;
  const p = plan.data;
  const all = items.data ?? [];
  const waves = p?.waves ?? [];
  const shown = waveFilter === "" ? all : all.filter((i) => String(i.wave) === waveFilter);
  const byWave = new Map<number, MigrationItem[]>();
  for (const i of shown) byWave.set(i.wave, [...(byWave.get(i.wave) ?? []), i]);
  const waveIds = [...new Set([...waves.map((w) => w.wave), ...shown.map((i) => i.wave)])].filter((w) => waveFilter === "" || String(w) === waveFilter).sort((a, b) => a - b);
  const pdf = async () => { try { await download(`/migration/plans/${id}/plan.pdf`, `${p?.codebase ?? "plan"}-migration-plan.pdf`); } catch (e) { toast.error(e instanceof Error ? e.message : "Download failed"); } };
  const csv = async () => { try { await download(`/migration/plans/${id}/export.csv`, `${p?.codebase ?? "plan"}-migration-backlog.csv`); } catch (e) { toast.error(e instanceof Error ? e.message : "Download failed"); } };
  const s = p?.plan_summary;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <Label htmlFor="plan-pick" className="mb-0">Plan</Label>
        <Select id="plan-pick" value={id} onChange={(e) => onPick(e.target.value)} className="h-9 w-[320px]">{(plans.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select>
        <div className="ml-auto flex flex-wrap gap-2">
          {canEdit && <Button onClick={() => (p?.generated_at ? setConfirmRegen(true) : gen.mutate(false))} loading={gen.isPending}><Sparkles /> {p?.generated_at ? "Regenerate plan" : "Generate plan"}</Button>}
          {p?.generated_at && <>
            <Button variant="secondary" onClick={pdf}><Download /> Plan PDF</Button>
            <Button variant="secondary" onClick={csv}><Download /> CSV</Button>
            {canEdit && <Button variant="secondary" onClick={() => setGh(true)}><FolderGit2 /> Export backlog</Button>}
          </>}
        </div>
      </div>
      {!p?.generated_at ? (
        <EmptyPanel icon={Route} title="Generate the plan" text="DevAtlas picks a strategy per project, orders the projects into waves (preparation first, then leaf-first) and creates a work item for every entry point. Nothing in your code changes." />
      ) : (
        <>
          {s && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <Stat label="Projects to migrate" value={s.to_migrate} hint={`${s.projects} in the codebase`} />
              <Stat label="Waves" value={s.waves} hint="after the preparation wave" />
              <Stat label="Work items" value={s.items} hint={`${p.counts.done} done`} />
              <Stat label="Estimated effort" value={`${Math.round(s.days)} d`} hint="sum of work items" />
              <Stat label="Strategies" value={`${s.by_strategy.in_place}/${s.by_strategy.strangler}/${s.by_strategy.rebuild}`} hint="in place / strangler / rebuild" />
            </div>
          )}
          <Card className="overflow-x-auto p-0">
            <div className="px-4 pt-4"><h2 className="font-semibold">Strategy per project</h2><p className="text-[12.5px] text-muted-foreground">Recommended from readiness and dependencies. Maintainers can override; regenerate to apply.</p></div>
            <table className="mt-2 w-full min-w-[760px] text-[13px]">
              <thead className="border-y border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground"><tr><th className="px-3 py-2 font-medium">Project</th><th className="px-3 py-2 font-medium">Score</th><th className="px-3 py-2 font-medium">Strategy</th><th className="px-3 py-2 font-medium">Recipe</th><th className="px-3 py-2 font-medium">Wave</th><th className="px-3 py-2 font-medium">Why</th></tr></thead>
              <tbody>{[...p.strategies].sort((a, b) => (a.wave ?? 99) - (b.wave ?? 99) || a.project.localeCompare(b.project)).map((st) => (
                <tr key={st.path} className="border-b border-border/60 align-top last:border-0">
                  <td className="px-3 py-2"><div className="font-medium">{st.project}</div><div className="text-[11.5px] text-muted-foreground">{st.kind} · {st.framework}</div></td>
                  <td className="px-3 py-2 font-mono">{st.score ?? "–"}</td>
                  <td className="px-3 py-2">
                    {canEdit && st.strategy !== "done" ? (
                      <Select aria-label={`Strategy for ${st.project}`} value={st.override ?? st.strategy} onChange={(e) => override.mutate({ path: st.path, strategy: e.target.value })} className="h-8 w-[130px] text-[13px]">
                        {["in_place", "strangler", "rebuild"].map((k) => <option key={k} value={k}>{STRATEGY[k].label}{k === st.strategy ? " (recommended)" : ""}</option>)}
                      </Select>
                    ) : <Pill tone={STRATEGY[st.override ?? st.strategy]?.tone ?? "neutral"}>{STRATEGY[st.override ?? st.strategy]?.label}</Pill>}
                    {st.override && <div className="mt-0.5 text-[11px] text-warning">overridden</div>}
                  </td>
                  <td className="px-3 py-2"><div>{st.label}</div><div className="text-[11.5px] text-muted-foreground">{st.automated !== "-" ? `${st.automated} automatable` : ""}</div></td>
                  <td className="px-3 py-2 font-mono">{st.wave ?? "–"}</td>
                  <td className="max-w-[340px] px-3 py-2 text-[12.5px] text-muted-foreground">{st.prerequisites.length > 0 && <div className="text-foreground">First: {st.prerequisites.join(" ")}</div>}{st.reasons[0]}</td>
                </tr>))}</tbody>
            </table>
          </Card>
          {deps.data?.summary && deps.data.nodes.length > 1 && <DependencyGraph g={deps.data} />}
          <MigrationRuns key={p.id} plan={p} canEdit={canEdit} />
          <ParityRecordings key={`rec-${p.id}`} plan={p} canEdit={canEdit} />
          <ParityReplays key={`par-${p.id}`} plan={p} canEdit={canEdit} />
          <ParityGateway key={`gw-${p.id}`} plan={p} canEdit={canEdit} />
          <div>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h2 className="font-semibold">Wave board</h2>
              <Select aria-label="Show wave" value={waveFilter} onChange={(e) => setWaveFilter(e.target.value)} className="h-8 w-[160px] text-[13px]">
                <option value="">All waves</option>{waves.map((w) => <option key={w.wave} value={String(w.wave)}>Wave {w.wave}</option>)}
              </Select>
              <span className="text-[12px] text-muted-foreground">Click an item for its route, auth, database use and notes.</span>
            </div>
            <div className="flex gap-3 overflow-x-auto pb-2">
              {waveIds.map((w) => {
                const meta = waves.find((x) => x.wave === w);
                const list = byWave.get(w) ?? [];
                return (
                  <div key={w} className="w-[300px] shrink-0 rounded-xl border border-border bg-secondary/30 p-2">
                    <div className="px-1.5 pb-2"><div className="text-[13px] font-semibold">{meta?.name ?? `Wave ${w}`}</div>
                      <div className="text-[11.5px] text-muted-foreground">{list.length} items · {Math.round(list.reduce((n, i) => n + (i.estimate_days ?? 0), 0) * 10) / 10} d{meta?.goal ? ` · ${meta.goal}` : ""}</div></div>
                    <div className="max-h-[520px] space-y-1.5 overflow-y-auto">
                      {list.map((i) => (
                        <div key={i.id} className="rounded-lg border border-border bg-card p-2">
                          <button type="button" onClick={() => setOpen(i)} className="w-full text-left">
                            <div className="flex items-center gap-1.5"><Pill>{KIND_LABEL[i.kind] ?? i.kind}</Pill>{i.estimate_days != null && <span className="text-[11px] text-muted-foreground">{i.estimate_days} d</span>}{i.issue_url && <span className="text-[11px] text-primary">issue</span>}</div>
                            <div className="mt-1 break-words text-[12.5px] font-medium">{i.title}</div>
                          </button>
                          <div className="mt-1.5">
                            {canEdit ? (
                              <Select aria-label={`Status of ${i.title}`} value={i.status} onChange={(e) => setStatus.mutate({ item: i.id, status: e.target.value as MigrationItem["status"] })} className="h-7 w-full text-[12px]">
                                {ITEM_STATUS.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
                              </Select>
                            ) : <Pill tone={STATUS_TONE[i.status]}>{ITEM_STATUS.find((x) => x.id === i.status)?.label}</Pill>}
                          </div>
                        </div>
                      ))}
                      {list.length === 0 && <p className="px-1.5 text-[12px] text-muted-foreground">No items.</p>}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
          {canEdit && (
            <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (title.trim().length >= 3) add.mutate(); }} className="grid gap-2 rounded-xl border border-border p-3 md:grid-cols-[1fr_100px_120px_auto] md:items-end">
              <div><Label htmlFor="item-title">Add a work item by hand</Label><Input id="item-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Replace the Crystal report on Orders" /></div>
              <div><Label htmlFor="item-wave">Wave</Label><Input id="item-wave" type="number" min={0} max={99} value={wave} onChange={(e) => setWave(Number(e.target.value) || 0)} /></div>
              <div><Label htmlFor="item-days">Estimate (days)</Label><Input id="item-days" type="number" min={0} step={0.5} value={days} onChange={(e) => setDays(e.target.value)} /></div>
              <Button type="submit" disabled={title.trim().length < 3} loading={add.isPending}><Plus /> Add</Button>
            </form>
          )}
        </>
      )}
      <ItemDialog item={open} canEdit={canEdit} onClose={() => setOpen(null)} />
      <Dialog open={confirmRegen} onOpenChange={setConfirmRegen}>
        <DialogContent title="Regenerate the plan?" description="Strategies and waves are recalculated from the latest import. Work items still 'To do' are rebuilt; items already started, manual items and exported issue links are kept. Strategy overrides are kept.">
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirmRegen(false)}>Cancel</Button><Button onClick={() => gen.mutate(true)} loading={gen.isPending}>Regenerate</Button></div>
        </DialogContent>
      </Dialog>
      <Dialog open={gh} onOpenChange={setGh}>
        <DialogContent title="Export the backlog" description="One issue or work item per plan item that has none yet, labelled migration and dotnet-10. Items already exported to any tracker are skipped.">
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); exportGh.mutate(); }}>
            <div><Label htmlFor="tr-pick">Tracker</Label>
              <Select id="tr-pick" value={tracker} onChange={(e) => setTracker(e.target.value as typeof tracker)} className="h-9">
                {(Object.keys(TRACKERS) as (keyof typeof TRACKERS)[]).map((k) => <option key={k} value={k}>{TRACKERS[k].label}{integrations.data && !integrations.data[TRACKERS[k].flag] ? " (not set up)" : ""}</option>)}
              </Select></div>
            {tracker === "github" && <div><Label htmlFor="gh-repo">Repository</Label><Input id="gh-repo" value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="owner/name" className="font-mono" /></div>}
            {tracker === "jira" && <div className="grid grid-cols-2 gap-2">
              <div><Label htmlFor="jr-key">Project key</Label><Input id="jr-key" value={jiraKey} onChange={(e) => setJiraKey(e.target.value.toUpperCase())} placeholder="SHOP" className="font-mono" /></div>
              <div><Label htmlFor="jr-type">Issue type</Label><Input id="jr-type" value={jiraType} onChange={(e) => setJiraType(e.target.value)} /></div></div>}
            {tracker === "azure-boards" && <div className="grid grid-cols-3 gap-2">
              <div><Label htmlFor="az-org">Organization</Label><Input id="az-org" value={azOrg} onChange={(e) => setAzOrg(e.target.value)} placeholder="contoso" /></div>
              <div><Label htmlFor="az-proj">Project</Label><Input id="az-proj" value={azProject} onChange={(e) => setAzProject(e.target.value)} /></div>
              <div><Label htmlFor="az-type">Work item type</Label><Input id="az-type" value={azType} onChange={(e) => setAzType(e.target.value)} /></div></div>}
            <p className="text-[12px] text-muted-foreground">Needs {TRACKERS[tracker].env} in backend/.env. Up to 100 items per run, in wave order. This creates real items in that tracker.</p>
            <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={() => setGh(false)}>Cancel</Button><Button type="submit" disabled={!exportReady} loading={exportGh.isPending}><FolderGit2 /> Create {TRACKERS[tracker].items}</Button></div>
          </form>
        </DialogContent>
      </Dialog>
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
              <TabsTrigger value="items">Plan and waves</TabsTrigger>
            </TabsList>
            <TabsContent value="portfolio" className="pt-5"><Portfolio canEdit={canEdit} onPlan={(id) => go("items", id)} /></TabsContent>
            <TabsContent value="plans" className="pt-5"><Plans canEdit={canEdit} selected={plan} onSelect={(id) => go("items", id)} /></TabsContent>
            <TabsContent value="items" className="pt-5"><PlanView canEdit={canEdit} planId={plan} onPick={(id) => go("items", id)} /></TabsContent>
          </Tabs>
          <MicroLabel className="block text-center">Phase 1 of the plan: portfolio, strategies, waves and backlog</MicroLabel>
        </div>
      )}
    </AppShell>
  );
}
