import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Download, GitPullRequest, Play, Sparkles, Trash2, Wrench } from "lucide-react";
import { api, download, type FixRule, type MigrationPlan, type MigrationRun, type RunStep } from "@/lib/api";
import { cn, timeAgo } from "@/lib/utils";
import { useAuth } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { Pill } from "@/components/kb/Bits";

const STEPS: { id: RunStep; label: string; text: string }[] = [
  { id: "sdk_style", label: "SDK-style project files", text: "Old .csproj files become SDK-style, still on .NET Framework. packages.config moves to PackageReference; web projects use MSBuild.SDK.SystemWeb." },
  { id: "retarget", label: "Retarget to .NET Framework 4.8", text: "Projects, app.config, web.config and packages.config point at 4.8, the last Framework version and the best base for the move." },
  { id: "multitarget", label: "Multi-target class libraries", text: "Libraries with no System.Web, WCF or Windows-only code build for net48 and netstandard2.0, so old and new apps can share them." },
  { id: "code_fixes", label: "Roslyn code fixes", text: "Mechanical rewrites with the Roslyn analyzer. Each one adds a small shim so the code still builds on .NET Framework." },
];
const CONVERT_STEPS: { id: RunStep; label: string; text: string }[] = [
  { id: "scaffold", label: "Create the .NET 10 projects", text: "A .NET 10 project per old project in src.net10/, same folders: Program.cs from Global.asax and App_Start, appsettings.json from web.config (secrets replaced by placeholders), views with bundles turned into tags, static files in wwwroot, packages mapped. The old projects stay as they are." },
  { id: "razor_pages", label: "Web Forms to Razor Pages", text: "For Web Forms projects: one Razor Page per .aspx at its old URL, layouts from master pages, view components from user controls, form fields and validators as bound properties with DataAnnotations, buttons as OnPost handlers, GridView and Repeater as loops. Handlers are stubs that carry the old code-behind as comments." },
  { id: "codebehind", label: "Translate the code-behind", text: "Each code-behind method becomes a private method of its page model, run in Web Forms order (Page_Init, Page_Load, the handler, Page_PreRender). Rules translate controls, IsPostBack, ViewState (kept in a protected hidden field), Session, Application, redirects and validation. The project is compiled and any method that does not build goes back to a stub with a TODO. With AI on for this codebase, those methods are sent one at a time (secrets masked) and kept only if they compile, marked as AI-made." },
  { id: "classic_asp", label: "Classic ASP to Razor Pages", text: "For classic ASP sites: a .NET 10 project in src.net10/ with one Razor Page per .asp at its old URL. The VBScript is translated to C# on a small runtime that keeps VBScript's rules: Request, Response, Session, Application, global.asa, ADODB on Dapper, Scripting.Dictionary. Includes are inlined as ASP did; static files go to wwwroot; other COM objects become an interface and a stub. What does not compile becomes a TODO; with AI on for this codebase those parts are tried by the AI and kept only if they compile." },
  { id: "corewcf", label: "WCF to CoreWCF", text: "For WCF service projects: a .NET 10 project on CoreWCF in src.net10/ with the same contracts, data contracts and addresses (the .svc path, or the old base address), so existing clients keep working. Endpoints, bindings (basicHttp, wsHttp, netTcp, webHttp, named pipes) and behaviours come from system.serviceModel; WSDL stays at ?wsdl. Bindings CoreWCF cannot host (wsDualHttp, MSMQ, Message security, custom) are left out and listed in COREWCF.md for a decision." },
  { id: "rest_api", label: "REST API for services", text: "For WCF contracts and .asmx web services: minimal API endpoints under /api/<service>/<operation> that call the existing service class (GET for simple reads, POST otherwise), with routes that keep ASP.NET AJAX callers of /Name.asmx/Op working. SERVICE-CLIENTS.md lists the old and new address of each operation and how to move clients. Run after the CoreWCF step (WCF) or the scaffold step (.asmx)." },
  { id: "remoting", label: "Remoting and COM+", text: "Neither runs on .NET 10. From the code map: each remoted type (MarshalByRefObject) and serviced component, its contract, hosting (channel, port, URI, mode), COM+ features with their .NET 10 replacement, and every caller with file and line, in src.net10/REMOTING-COMPLUS.md. Each server project also gets a gRPC service skeleton in src.net10/<Assembly>.Grpc/ with a stub per method to port." },
  { id: "reports", label: "Reporting inventory", text: "Lists the .rdlc, .rdl and Crystal .rpt reports with their data sources, datasets, queries, parameters, subreports and custom code, and the pages and code that load them with the data they pass. Each gets a recommended target on .NET 10 (Reporting Services, the community ReportViewer port, or a Razor page with a PDF library) and a size. Nothing is converted: see src.net10/REPORTS.md." },
  { id: "grpc_api", label: "gRPC for services", text: "For WCF contracts and .asmx web services: one .proto per project generated from the contract and data contracts, with a gRPC service that calls the existing class. Operations whose types have no proto form (dictionaries, DataSet, object) are left out and listed. SERVICE-CLIENTS.md has the client notes." },
  { id: "state_map", label: "Map ViewState, Session and Application", text: "An inventory of every ViewState, Session, Application and Cache key the old code reads or writes, with what each becomes on .NET 10: ViewState a protected hidden field, Session ASP.NET Core session (or TempData when read once, claims when it holds who the user is), Application configuration or a singleton, Cache IMemoryCache. Keys that need a decision (objects in session, Application changed by requests, keys set somewhere else) are flagged for review. Writes src.net10/STATE-MAP.md." },
  { id: "rewrite", label: "Rewrite MVC and Web API code", text: "Roslyn rewrites in src.net10/: namespaces, action results, Request APIs, attributes, ApiController to ControllerBase with routes and verbs, ConfigurationManager and HttpContext.Current. TODO comments where a safe rewrite isn't possible." },
  { id: "recorder", label: "Add the request recorder", text: "Recorder middleware in each .NET 10 web app (off until DevAtlas:Recorder:Enabled is true) and a YARP proxy in src.net10/DevAtlas.Recorder that records traffic to the old app. Both mask personal data with the plan's rules and write parity-recordings/*.jsonl to import below." },
  { id: "adapters", label: "Share session and sign-in (System.Web adapters)", text: "Adds the System.Web adapters 2.3.0: in the .NET 10 app (remote session and authentication from the old app once RemoteApp:Url and RemoteApp:ApiKey are set) and, on this branch, in the old app (remote app server in Global.asax, module in Web.config). Session keys found in the old code are registered on both sides." },
  { id: "characterize", label: "Generate characterization tests", text: "An xUnit project next to each .NET 10 web app that starts it in memory and sends it the GET requests recorded from the old app; the old app's masked answers are the expected results (Snapshots/*.json), compared like Replay and compare. Import old-app recordings first." },
  { id: "gateway", label: "Create the strangler gateway", text: "A YARP gateway in src.net10/DevAtlas.Gateway with one route per entry point, all on the old app. It reads its route table from DevAtlas with a gateway key (Gateway card below) and keeps the last one in gateway-routes.json." },
  { id: "build_fix", label: "Build, fix and try it", text: "Builds the .NET 10 projects, applies rule fixes and builds again. Errors left over become work items. If it builds, DevAtlas starts the web app and requests the home page." },
];
const ALL_STEPS = [...STEPS, ...CONVERT_STEPS];
const RULES: { id: FixRule; label: string }[] = [
  { id: "httpcontext", label: "HttpContext.Current to an injectable shim" },
  { id: "appsettings", label: "ConfigurationManager.AppSettings to a typed AppSettings class" },
  { id: "binaryformatter", label: "Flag BinaryFormatter use with a TODO (removed in .NET 9+)" },
];
const STATUS: Record<MigrationRun["status"], { label: string; tone: "green" | "amber" | "red" | "violet" | "neutral" }> = {
  queued: { label: "Queued", tone: "neutral" }, running: { label: "Running", tone: "amber" }, succeeded: { label: "Succeeded", tone: "green" },
  build_failed: { label: "Build failed", tone: "red" }, no_changes: { label: "No changes", tone: "neutral" }, failed: { label: "Failed", tone: "red" },
  discarded: { label: "Discarded", tone: "neutral" },
};
const STEP_LABEL = Object.fromEntries(ALL_STEPS.map((s) => [s.id, s.label]));
const live = (r?: MigrationRun) => !!r && (r.status === "queued" || r.status === "running");

function Diff({ text, truncated }: { text: string; truncated?: boolean }) {
  const files = text.split(/^(?=diff --git )/m).filter((f) => f.startsWith("diff --git"));
  return (
    <div className="space-y-2">
      {files.map((f, i) => {
        const name = f.match(/^diff --git a\/(.+?) b\//)?.[1] ?? `file ${i + 1}`;
        const lines = f.split("\n");
        const add = lines.filter((l) => l.startsWith("+") && !l.startsWith("+++")).length;
        const del = lines.filter((l) => l.startsWith("-") && !l.startsWith("---")).length;
        return (
          <details key={i} open={files.length <= 4} className="rounded-lg border border-border">
            <summary className="cursor-pointer px-3 py-1.5 font-mono text-[12px]">{name} <span className="text-success">+{add}</span> <span className="text-destructive">-{del}</span></summary>
            <pre className="max-h-[420px] overflow-auto border-t border-border bg-secondary/30 p-2 text-[11.5px] leading-[1.45]">
              {lines.slice(4).map((l, j) => (
                <div key={j} className={cn(l.startsWith("+") && "bg-success/10 text-success", l.startsWith("-") && "bg-destructive/10 text-destructive", l.startsWith("@@") && "text-muted-foreground")}>{l || " "}</div>
              ))}
            </pre>
          </details>
        );
      })}
      {truncated && <p className="text-[12px] text-muted-foreground">The diff was too large to show in full. Download the patch for all of it.</p>}
      {files.length === 0 && <p className="text-[12px] text-muted-foreground">No diff.</p>}
    </div>
  );
}

function Net10Summary({ r }: { r: MigrationRun }) {
  const n = r.net10!;
  const made = (n.net10_projects ?? []).filter((p) => !p.skipped);
  return (
    <div className="space-y-2 rounded-lg border border-border p-2">
      <div className="font-medium">.NET 10</div>
      {made.length > 0 && <ul className="list-disc pl-5 text-[12.5px]">{made.map((p) => <li key={p.project}><span className="font-mono">{p.new_project}</span> <span className="text-muted-foreground">({p.shape}, {p.sdk}, {p.lines} lines of C#)</span></li>)}</ul>}
      {n.rewrite_stats && <p className="text-[12.5px] text-muted-foreground">{n.rewrite_stats.rewrites} rewrites in {n.rewrite_stats.files_changed} of {n.rewrite_stats.files} files; {n.rewrite_stats.todos} TODOs left for people.</p>}
      {n.smoke && (
        <p className="text-[12.5px]"><Pill tone={n.smoke.ok ? "green" : "red"}>{n.smoke.ok ? "runs" : "did not start"}</Pill>{" "}
          GET / answered {n.smoke.status ?? "nothing"}{n.smoke.title ? ` ("${n.smoke.title}")` : ""}{n.smoke.error ? `: ${n.smoke.error}` : ""}. This shows it starts, not that it behaves the same: the parity checks in phase 4 do that.</p>
      )}
      {n.recorder && <p className="text-[12.5px] text-muted-foreground">Request recorder: <span className="font-mono">{n.recorder.proxy}</span> in front of {n.recorder.old_url ?? "the old app (set its address in appsettings.json)"}; middleware in {n.recorder.web_projects.length} .NET 10 web project(s).</p>}
      {n.razor_pages && n.razor_pages.pages.length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">Razor Pages: {n.razor_pages.pages.length} page(s), {n.razor_pages.pages.reduce((k, p) => k + p.todos, 0)} TODO marker(s) in the markup</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{n.razor_pages.pages.map((p) => <li key={p.project + p.page}><span className="font-mono">{p.page}</span> to <span className="font-mono">{p.razor}</span> at {p.route}{p.handlers.length ? `; handlers ${p.handlers.join(", ")}` : ""}{p.todos ? `; ${p.todos} TODO` : ""}</li>)}</ul>
          {n.razor_pages.notes.length > 1 && <ul className="mt-1 max-h-[160px] overflow-auto pl-4 text-[11.5px] text-muted-foreground">{n.razor_pages.notes.slice(1).map((t, i) => <li key={i}>{t}</li>)}</ul>}</details>
      )}
      {n.codebehind && n.codebehind.projects.length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">Code-behind: {n.codebehind.translated} method(s) by rules, {n.codebehind.ai} by AI, {n.codebehind.stubbed} stub(s) with a TODO; build {n.codebehind.projects.every((p) => p.build_ok) ? "passes" : "still fails"}</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{n.codebehind.projects.flatMap((p) => p.methods.map((m) => <li key={p.project + m.page + m.method}><span className="font-mono">{m.page}</span> {m.method}: <Pill tone={m.how === "rules" ? "green" : m.how === "stub" ? "amber" : "violet"}>{m.how}</Pill></li>))}</ul>
          {n.codebehind.notes.length > 0 && <ul className="mt-1 max-h-[160px] overflow-auto pl-4 text-[11.5px] text-muted-foreground">{n.codebehind.notes.map((t, i) => <li key={i}>{t}</li>)}</ul>}</details>
      )}
      {n.classic_asp && n.classic_asp.sites.map((s) => (
        <details key={s.site}><summary className="cursor-pointer text-[12.5px]">Classic ASP {s.site}: {s.pages.length} page(s) in <span className="font-mono">{s.project}</span>, {s.todos} TODO(s); build {s.build_ok ? "passes" : "still fails"}{s.com.length ? `; COM to implement: ${s.com.join(", ")}` : ""}</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{s.pages.map((p) => <li key={p.page}><span className="font-mono">{p.page}</span> at {p.route}{p.todos ? `; ${p.todos} TODO` : ""}{p.stubs.length ? `; stubs: ${p.stubs.join(", ")}` : ""}{p.ai.length ? `; AI: ${p.ai.join(", ")}` : ""}</li>)}</ul>
          {n.classic_asp!.notes.length > 0 && <ul className="mt-1 max-h-[160px] overflow-auto pl-4 text-[11.5px] text-muted-foreground">{n.classic_asp!.notes.map((t, i) => <li key={i}>{t}</li>)}</ul>}</details>
      ))}
      {n.corewcf && n.corewcf.services.map((s) => (
        <details key={s.project}><summary className="cursor-pointer text-[12.5px]">CoreWCF {s.project}: {s.endpoints.filter((e) => e.supported).length} of {s.endpoints.length} endpoint(s) kept, {s.flags.length} to decide; build {s.build_ok ? "passes" : "still fails"}</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{s.endpoints.map((e, i) => <li key={i}><span className="font-mono">{e.address}</span> {e.binding} ({e.contract}) <Pill tone={e.supported ? "green" : "amber"}>{e.supported ? "kept" : "left out"}</Pill>{e.reason ? <span className="text-muted-foreground"> {e.reason}</span> : null}</li>)}</ul>
          {s.flags.length > 0 && <ul className="mt-1 max-h-[160px] overflow-auto pl-4 text-[11.5px] text-muted-foreground">{s.flags.map((t, i) => <li key={i}>{t}</li>)}</ul>}</details>
      ))}
      {(["rest_api", "grpc_api"] as const).map((k) => n[k]?.projects.map((p) => (
        <details key={k + p.project}><summary className="cursor-pointer text-[12.5px]">{k === "rest_api" ? "REST" : "gRPC"} {p.project}: {p.operations} operation(s) in {p.services.length} service(s), {p.left_out.length} left out; build {p.build_ok ? "passes" : "still fails"} (SERVICE-CLIENTS.md)</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px] font-mono">{(k === "rest_api" ? p.routes : p.rpcs).map((r) => <li key={r}>{r}</li>)}</ul>
          {p.left_out.length > 0 && <ul className="mt-1 max-h-[160px] overflow-auto pl-4 text-[11.5px] text-muted-foreground">{p.left_out.map((t, i) => <li key={i}>{t}</li>)}</ul>}</details>
      )))}
      {n.remoting && n.remoting.projects.map((p) => (
        <details key={p.project}><summary className="cursor-pointer text-[12.5px]">Remoting/COM+ {p.project}: {p.components.length} type(s), {p.components.reduce((k, c) => k + c.callers, 0)} caller(s){p.skeleton ? <>; gRPC skeleton in <span className="font-mono">{p.skeleton}</span>, build {p.build_ok ? "passes" : "still fails"}</> : ""} (src.net10/REMOTING-COMPLUS.md)</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{p.components.map((c) => <li key={c.type}><span className="font-mono">{c.type}</span> <Pill tone="amber">{c.tech}</Pill> {c.methods} method(s), {c.callers} caller(s){c.hosting.length ? `; ${c.hosting.join(", ")}` : ""}{c.complus.length ? `; COM+: ${c.complus.join(", ")}` : ""}{c.left_out.length ? <span className="text-muted-foreground">; not in gRPC: {c.left_out.join("; ")}</span> : null}</li>)}</ul></details>
      ))}
      {n.reports && n.reports.reports.length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">Reports: {n.reports.reports.length} found (src.net10/REPORTS.md); nothing converted</summary>
          <ul className="mt-1 max-h-[220px] overflow-auto pl-4 text-[11.5px]">{n.reports.reports.map((r) => <li key={r.file}><span className="font-mono">{r.file}</span> {r.kind}: {r.target_label} <Pill tone={r.size === "L" ? "amber" : "green"}>{r.size}</Pill>{r.unused ? <span className="text-muted-foreground"> not loaded by any code</span> : <span className="text-muted-foreground"> used by {r.used_by.join(", ")}</span>}{r.error ? <span className="text-muted-foreground">; {r.error}</span> : null}</li>)}</ul></details>
      )}
      {n.state_map && n.state_map.rows.length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">State map: {n.state_map.rows.length} key(s), {n.state_map.review} to review (src.net10/STATE-MAP.md)</summary>
          <ul className="mt-1 max-h-[220px] overflow-auto pl-4 text-[11.5px]">{n.state_map.rows.map((r) => <li key={r.app + r.scope + r.key + r.pages.join()}>{r.scope} <span className="font-mono">{r.key}</span>: {r.target}{r.review && <> <Pill tone="amber">review</Pill> <span className="text-muted-foreground">{r.why}</span></>}</li>)}</ul></details>
      )}
      {n.adapters && <p className="text-[12.5px] text-muted-foreground">System.Web adapters: {n.adapters.changed.length} file(s) changed. {n.adapters.notes.join(" ")}</p>}
      {n.gateway && <p className="text-[12.5px] text-muted-foreground">Gateway: <span className="font-mono">{n.gateway.project}</span>. {n.gateway.notes.slice(1).join(" ")}</p>}
      {n.characterization && <p className="text-[12.5px] text-muted-foreground">Characterization tests: {n.characterization.cases ?? 0} case(s) in <span className="font-mono">{n.characterization.projects.join(", ")}</span>. Run <span className="font-mono">dotnet test</span> there with the new app's test configuration.</p>}
      {(n.leftovers ?? []).length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">{n.leftovers!.reduce((k, g) => k + g.count, 0)} build errors left, in {n.leftovers!.length} files (now work items on the wave board)</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 font-mono text-[11.5px]">{n.leftovers!.flatMap((g) => g.errors.map((e, i) => <li key={g.file + i}>{g.file}({e.line}): {e.code} {e.message}</li>))}</ul></details>
      )}
      {(n.todos ?? []).length > 0 && (
        <details><summary className="cursor-pointer text-[12.5px]">{n.todos!.length} TODO(DevAtlas) comments to review</summary>
          <ul className="mt-1 max-h-[200px] overflow-auto pl-4 text-[11.5px]">{n.todos!.map((t, i) => <li key={i}><span className="font-mono">{t.file}:{t.line}</span> {t.text}</li>)}</ul></details>
      )}
    </div>
  );
}

function RunDetail({ runId, canEdit, onClose }: { runId: string; canEdit: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const run = useQuery({
    queryKey: ["migration", "run", runId], queryFn: () => api<MigrationRun>(`/migration/runs/${runId}`),
    refetchInterval: (q) => (live(q.state.data) ? 2000 : false),
  });
  const [confirm, setConfirm] = useState<"pr" | "discard" | null>(null);
  const [tab, setTab] = useState<"summary" | "diff" | "log">("summary");
  const after = () => { setConfirm(null); qc.invalidateQueries({ queryKey: ["migration"] }); };
  const pr = useMutation({
    mutationFn: () => api<MigrationRun>(`/migration/runs/${runId}/pull-request`, { body: {} }),
    onSuccess: (r) => { after(); toast.success("Draft pull request opened"); if (r.pr_url) window.open(r.pr_url, "_blank", "noopener"); },
    onError: (e) => { setConfirm(null); toast.error(e instanceof Error ? e.message : "Could not open the pull request"); },
  });
  const discard = useMutation({
    mutationFn: () => api<MigrationRun>(`/migration/runs/${runId}/discard`, { body: {} }),
    onSuccess: () => { after(); toast.success("Branch and worktree removed"); },
    onError: (e) => { setConfirm(null); toast.error(e instanceof Error ? e.message : "Could not discard the run"); },
  });
  const r = run.data;
  const patch = async () => { try { await download(`/migration/runs/${runId}/patch`, `${r?.branch.replace(/\//g, "-") ?? "run"}.patch`); } catch (e) { toast.error(e instanceof Error ? e.message : "Download failed"); } };
  const hasBranch = !!r?.commit && r.status !== "discarded";
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={r ? `Run on ${r.branch}` : "Run"} description={r ? `${r.steps.map((s) => STEP_LABEL[s]).join(", ")}. Started ${r.started_at ? timeAgo(r.started_at) : ""} by ${r.started_by}.` : ""} className="w-[min(94vw,980px)]">
        {!r ? <p className="text-[13px] text-muted-foreground">Loading…</p> : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={STATUS[r.status].tone}>{STATUS[r.status].label}</Pill>
              {r.workspace && <span className="text-[12px] text-muted-foreground">{r.workspace.mode === "worktree" ? "git worktree on a new branch" : "snapshot copy (folder is not in git)"}</span>}
              {r.build && <Pill tone={r.build.ok ? "green" : "red"}>build {r.build.ok ? "passed" : `failed: ${r.build.error_count} errors`} · {r.build.seconds}s</Pill>}
              {r.build?.tests && <Pill tone={r.build.tests.ok ? "green" : "red"}>tests {r.build.tests.passed ?? "?"} passed, {r.build.tests.failed ?? "?"} failed</Pill>}
              {r.pr_url && <a href={r.pr_url} target="_blank" rel="noreferrer" className="text-[12.5px] text-primary underline">pull request</a>}
              <div className="ml-auto flex gap-1">
                {(["summary", "diff", "log"] as const).map((t) => <Button key={t} size="sm" variant={tab === t ? "primary" : "secondary"} onClick={() => setTab(t)}>{t === "summary" ? "Summary" : t === "diff" ? `Diff${r.files_changed ? ` (${r.files_changed})` : ""}` : "Log"}</Button>)}
              </div>
            </div>
            {r.error && <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-2 text-[12.5px] text-destructive">{r.error}</div>}
            {tab === "summary" && (
              <div className="space-y-2 text-[13px]">
                {live(r) && <p className="text-muted-foreground">Working… the log updates every 2 seconds.</p>}
                {r.results.map((x) => (
                  <div key={x.step} className="rounded-lg border border-border p-2">
                    <div className="font-medium">{STEP_LABEL[x.step]} <span className="font-normal text-muted-foreground">· {x.changed.length} files</span></div>
                    {x.notes.length > 0 && <ul className="mt-1 list-disc pl-5 text-[12.5px] text-muted-foreground">{x.notes.slice(0, 12).map((n, i) => <li key={i}>{n}</li>)}</ul>}
                  </div>
                ))}
                {r.net10 && <Net10Summary r={r} />}
                {r.build && !r.build.ok && r.build.errors.length > 0 && (
                  <div className="rounded-lg border border-border p-2"><div className="font-medium">Build errors</div>
                    <pre className="mt-1 max-h-[220px] overflow-auto whitespace-pre-wrap text-[11.5px] text-destructive">{r.build.errors.join("\n")}</pre></div>
                )}
                {r.workspace && <p className="break-all text-[12px] text-muted-foreground">Worktree: <span className="font-mono">{r.workspace.worktree}</span>. Your own folder was not changed.</p>}
              </div>
            )}
            {tab === "diff" && <Diff text={r.diff ?? ""} truncated={r.diff_truncated} />}
            {tab === "log" && <pre className="max-h-[460px] overflow-auto rounded-lg border border-border bg-secondary/30 p-2 text-[11.5px] leading-[1.45]">{r.log || "No output yet."}</pre>}
            <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-3">
              {hasBranch && <Button variant="secondary" onClick={patch}><Download /> Download patch</Button>}
              {canEdit && hasBranch && r.status === "succeeded" && !r.pr_url && r.workspace?.mode === "worktree" && <Button onClick={() => setConfirm("pr")}><GitPullRequest /> Open pull request</Button>}
              {canEdit && !live(r) && r.status !== "discarded" && <Button variant="secondary" onClick={() => setConfirm("discard")}><Trash2 /> Discard</Button>}
            </div>
          </div>
        )}
        <Dialog open={confirm === "pr"} onOpenChange={(o) => !o && setConfirm(null)}>
          <DialogContent title="Open a draft pull request?" description={`This pushes ${r?.branch} to the repository's origin (GitHub, Azure DevOps or Bitbucket) and opens a draft pull request against its default branch. Linked work items move to In review. Needs that host's token in backend/.env (GITHUB_TOKEN, AZURE_DEVOPS_TOKEN or BITBUCKET_TOKEN).`}>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirm(null)}>Cancel</Button><Button onClick={() => pr.mutate()} loading={pr.isPending}><GitPullRequest /> Push and open</Button></div>
          </DialogContent>
        </Dialog>
        <Dialog open={confirm === "discard"} onOpenChange={(o) => !o && setConfirm(null)}>
          <DialogContent title="Discard this run?" description={`Deletes the worktree and the local branch ${r?.branch}. A branch already pushed to GitHub stays there. Your own folder is not touched.`}>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirm(null)}>Cancel</Button><Button variant="destructive" onClick={() => discard.mutate()} loading={discard.isPending}><Trash2 /> Discard</Button></div>
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

function PlanAI({ plan }: { plan: MigrationPlan }) {
  const { isOwner } = useAuth();
  const qc = useQueryClient();
  const set = useMutation({
    mutationFn: (enabled: boolean) => api<MigrationPlan>(`/migration/plans/${plan.id}/ai`, { method: "PUT", body: { enabled } }),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success(p.ai_enabled ? "AI is on for this codebase" : "AI is off for this codebase"); },
    onError: (e: Error) => toast.error(e.message),
  });
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2 text-[12.5px]">
      <Sparkles className="h-4 w-4 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="font-medium">AI help for translation: {plan.ai_enabled ? "on" : "off"}</span>
        <span className="block text-muted-foreground">Off by default. When on (and AI is set up in Admin → Settings), code the rules cannot translate is sent to the AI provider one method at a time, with connection strings and secrets masked. Its code is kept only if it compiles, and is marked as AI-made.</span>
      </span>
      {isOwner ? <Button size="sm" variant="secondary" loading={set.isPending} onClick={() => set.mutate(!plan.ai_enabled)}>{plan.ai_enabled ? "Switch off" : "Switch on"}</Button>
        : <span className="text-muted-foreground">Only an owner can change this.</span>}
    </div>
  );
}

export function MigrationRuns({ plan, canEdit }: { plan: MigrationPlan; canEdit: boolean }) {
  const qc = useQueryClient();
  const runs = useQuery({
    queryKey: ["migration", "runs", plan.id], queryFn: () => api<MigrationRun[]>(`/migration/plans/${plan.id}/runs`),
    refetchInterval: (q) => ((q.state.data ?? []).some(live) ? 2000 : false),
  });
  const [start, setStart] = useState(false);
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [path, setPath] = useState(plan.source_path ?? "");
  const [steps, setSteps] = useState<RunStep[]>(["sdk_style", "retarget"]);
  const [rules, setRules] = useState<FixRule[]>(["httpcontext", "appsettings", "binaryformatter"]);
  const [build, setBuild] = useState(true);
  const [tests, setTests] = useState(false);
  const [baseRun, setBaseRun] = useState("");
  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const go = useMutation({
    mutationFn: () => api<MigrationRun>(`/migration/plans/${plan.id}/runs`, { body: { source_path: path.trim(), steps: ALL_STEPS.map((s) => s.id).filter((s) => steps.includes(s)), rules, build, tests, base_run_id: baseRun || null } }),
    onSuccess: (r) => { setStart(false); qc.invalidateQueries({ queryKey: ["migration"] }); setOpenRun(r.id); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not start the run"),
  });
  const list = runs.data ?? [];
  const busy = list.some(live);
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div><h2 className="font-semibold">Prepare and convert</h2>
          <p className="max-w-[720px] text-[12.5px] text-muted-foreground">Automated changes on a migration branch: preparation on .NET Framework (SDK-style projects, 4.8, multi-targeted libraries, code fixes), then a .NET 10 copy side by side in src.net10/. DevAtlas builds the result. It works in a separate git worktree and never edits your folder.</p></div>
        {canEdit && <Button className="ml-auto" onClick={() => { setPath(plan.source_path ?? path); setStart(true); }} disabled={busy}><Play /> {busy ? "Run in progress" : "New run"}</Button>}
      </div>
      {canEdit && <div className="mt-3"><PlanAI plan={plan} /></div>}
      {list.length > 0 ? (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[680px] text-[13px]">
            <thead className="border-y border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground"><tr><th className="px-3 py-2 font-medium">Started</th><th className="px-3 py-2 font-medium">Steps</th><th className="px-3 py-2 font-medium">Status</th><th className="px-3 py-2 font-medium">Build</th><th className="px-3 py-2 font-medium">Branch</th></tr></thead>
            <tbody>{list.map((r) => (
              <tr key={r.id} onClick={() => setOpenRun(r.id)} className="cursor-pointer border-b border-border/60 last:border-0 hover:bg-secondary/40">
                <td className="px-3 py-2">{r.started_at ? timeAgo(r.started_at) : "–"}<div className="text-[11.5px] text-muted-foreground">{r.started_by}</div></td>
                <td className="px-3 py-2 text-[12.5px]">{r.steps.map((s) => STEP_LABEL[s]).join(", ")}</td>
                <td className="px-3 py-2"><Pill tone={STATUS[r.status].tone}>{STATUS[r.status].label}</Pill>{r.pr_url && <span className="ml-1.5 text-[11.5px] text-primary">PR</span>}</td>
                <td className="px-3 py-2 text-[12.5px]">{r.build ? (r.build.ok ? "passed" : `${r.build.error_count} errors`) : r.build_requested ? "–" : "skipped"}</td>
                <td className="px-3 py-2 font-mono text-[11.5px]">{r.branch}</td>
              </tr>))}</tbody>
          </table>
        </div>
      ) : <p className="mt-3 text-[12.5px] text-muted-foreground">No runs yet.</p>}
      {openRun && <RunDetail runId={openRun} canEdit={canEdit} onClose={() => setOpenRun(null)} />}
      <Dialog open={start} onOpenChange={setStart}>
        <DialogContent title="Start a run" description="Changes are made on a new branch in a separate worktree, then built. Nothing is pushed until you choose Open pull request." className="max-h-[90vh] w-[min(94vw,640px)] overflow-y-auto">
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); go.mutate(); }}>
            <div><Label htmlFor="run-path">Solution folder on this machine</Label>
              <Input id="run-path" value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\\Users\\you\\source\\repos\\MyApp" className="font-mono" />
              <p className="mt-1 text-[11.5px] text-muted-foreground">Must be inside LOCAL_IMPORT_ROOTS. A folder in git gets a worktree branch; otherwise DevAtlas works on a snapshot copy and you download a patch.</p></div>
            <div className="space-y-2">
              <div className="text-[12px] font-semibold uppercase tracking-wide text-muted-foreground">Prepare on .NET Framework</div>
              {STEPS.map((s) => (
                <label key={s.id} className="flex gap-2.5 rounded-lg border border-border p-2 text-[13px]">
                  <input type="checkbox" checked={steps.includes(s.id)} onChange={() => setSteps(toggle(steps, s.id))} className="mt-0.5 h-4 w-4 accent-[hsl(var(--primary))]" />
                  <span><span className="font-medium">{s.label}</span><span className="block text-[12px] text-muted-foreground">{s.text}</span></span>
                </label>
              ))}
              {steps.includes("code_fixes") && (
                <div className="ml-7 space-y-1">{RULES.map((x) => (
                  <label key={x.id} className="flex items-center gap-2 text-[12.5px]"><input type="checkbox" checked={rules.includes(x.id)} onChange={() => setRules(toggle(rules, x.id))} className="h-4 w-4 accent-[hsl(var(--primary))]" /><Wrench className="h-3.5 w-3.5 text-muted-foreground" />{x.label}</label>
                ))}</div>
              )}
            </div>
            <div className="space-y-2">
              <div className="text-[12px] font-semibold uppercase tracking-wide text-muted-foreground">Convert to .NET 10 (side by side)</div>
              {CONVERT_STEPS.map((s) => (
                <label key={s.id} className="flex gap-2.5 rounded-lg border border-border p-2 text-[13px]">
                  <input type="checkbox" checked={steps.includes(s.id)} onChange={() => setSteps(toggle(steps, s.id))} className="mt-0.5 h-4 w-4 accent-[hsl(var(--primary))]" />
                  <span><span className="font-medium">{s.label}</span><span className="block text-[12px] text-muted-foreground">{s.text}</span>
                    {s.id === "codebehind" && <span className="mt-1 block text-[12px]">{plan.ai_enabled ? (plan.ai_ready ? `AI is on for this codebase (switched on by ${plan.ai_enabled_by ?? "an owner"}).` : "AI is on for this codebase, but not set up on the server (Admin → Settings), so this run uses rules only.") : "Rules only: AI is off for this codebase."}</span>}</span>
                </label>
              ))}
            </div>
            {list.some((r) => r.commit && r.status !== "discarded") && (
              <div><Label htmlFor="run-base">Start from</Label>
                <select id="run-base" value={baseRun} onChange={(e) => setBaseRun(e.target.value)} className="h-9 w-full rounded-lg border border-input bg-background px-2 text-[13px]">
                  <option value="">The folder as it is (last commit)</option>
                  {list.filter((r) => r.commit && r.status !== "discarded").map((r) => <option key={r.id} value={r.id}>Branch {r.branch} ({r.steps.map((s) => STEP_LABEL[s]).join(", ")})</option>)}
                </select></div>
            )}
            <div className="flex flex-wrap gap-4 text-[13px]">
              <label className="flex items-center gap-2"><input type="checkbox" checked={build} onChange={(e) => setBuild(e.target.checked)} className="h-4 w-4 accent-[hsl(var(--primary))]" />Build with dotnet build</label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={tests} disabled={!build} onChange={(e) => setTests(e.target.checked)} className="h-4 w-4 accent-[hsl(var(--primary))]" />Run tests</label>
            </div>
            <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={() => setStart(false)}>Cancel</Button>
              <Button type="submit" disabled={path.trim().length < 3 || steps.length === 0 || (steps.includes("code_fixes") && rules.length === 0)} loading={go.isPending}><Play /> Start run</Button></div>
          </form>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
