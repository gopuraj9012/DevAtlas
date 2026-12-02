import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Cloud, Cpu, Download, FileArchive, FolderGit2, FolderUp, GitBranch, HardDrive, Save, Trash2, type LucideIcon } from "lucide-react";
import { toast } from "sonner";
import { api, download, type AnalysisEnvelope, type AuthConfig, type ImportSource, type IngestResult as Result, type LocalConfig, type ProjectDetail } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Input, Label } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { AppShell } from "@/components/shell/AppShell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ErrorBanner, FrameworkBadge, PageHeader, SystemDot } from "@/components/kb/Bits";
import { RepoIngest, type RepoProvider } from "@/components/kb/RepoIngest";
import { IngestResult } from "@/components/kb/IngestResult";
import { AnalysisReport } from "@/components/kb/AnalysisReport";
import { FolderZipPicker, WhatGetsRead, type CodeFile } from "@/components/kb/CodePicker";

type Source = "folder" | "zip" | RepoProvider | "local";
const SOURCES: [Source, string, LucideIcon][] = [
  ["local", "Local solution", HardDrive],
  ["folder", "Upload a folder", FolderUp],
  ["zip", "Zip file", FileArchive],
  ["github", "GitHub", FolderGit2],
  ["bitbucket", "Bitbucket", Cloud],
  ["git", "Git URL", GitBranch],
];
const MAX_ZIP = 25 * 1024 * 1024;

/** A solution on the machine running DevAtlas, read by the Roslyn compiler with MSBuild (maintainers, allow-listed folders only). */
function LocalSolution({ config, busy, onAnalyse }: { config: LocalConfig; busy: boolean; onAnalyse: (b: { path: string; restore: boolean }) => void }) {
  const [path, setPath] = useState("");
  const [restore, setRestore] = useState(false);
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (path.trim()) onAnalyse({ path: path.trim(), restore }); }}>
      <div className="flex items-start gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent text-primary" aria-hidden><Cpu className="h-5 w-5" /></span>
        <div>
          <h2 className="font-semibold">Read a solution with the compiler</h2>
          <p className="mt-0.5 text-[13.5px] text-muted-foreground">
            DevAtlas opens the .sln on this machine the way Visual Studio does (Roslyn + MSBuild): exact overloads, interface calls through your DI registrations, project references and packages.
            The source never leaves the machine.
          </p>
        </div>
      </div>
      {!config.roslyn && <div className="rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-[12.5px]">The analyzer isn't built yet. On the API machine run <code className="font-mono">dotnet build -c Release tools/DevAtlas.Analyzer</code> and restart the API.</div>}
      <div>
        <Label htmlFor="local-path">Solution, project or folder path</Label>
        <Input id="local-path" value={path} onChange={(e) => setPath(e.target.value)} className="font-mono" placeholder={`${config.roots[0] ?? "C:\\source\\repos"}\\MyApp\\MyApp.sln`} spellCheck={false} />
        <p className="mt-1 text-[11.5px] text-muted-foreground">Allowed folders: {config.roots.map((r) => <code key={r} className="mr-2 font-mono">{r}</code>)}</p>
      </div>
      <label className="flex items-start gap-2 text-[13px]">
        <input type="checkbox" checked={restore} onChange={(e) => setRestore(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[hsl(var(--primary))]" />
        <span>Restore NuGet packages first <span className="text-muted-foreground">(runs dotnet restore; needed if the solution hasn't been built on this machine, so calls into packages resolve)</span></span>
      </label>
      <Button type="submit" loading={busy} disabled={!path.trim() || !config.roslyn}><Cpu /> Analyse with Roslyn (nothing is saved)</Button>
      {busy && <p className="text-[12px] text-muted-foreground">Loading projects with MSBuild. Large solutions can take a few minutes.</p>}
    </form>
  );
}

export default function Ingest() {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const target = params.get("project") ?? undefined;
  const isNew = params.get("new") === "1";
  const config = useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/auth/config"), staleTime: 60_000 });
  const project = useQuery({ queryKey: ["project", target], queryFn: () => api<ProjectDetail>(`/projects/${target}`), enabled: Boolean(target) });
  const { user } = useAuth();
  const canLocal = user?.role === "maintainer" || user?.role === "owner";
  const local = useQuery({ queryKey: ["local-config"], queryFn: () => api<LocalConfig>("/local/config"), enabled: canLocal, retry: false, staleTime: 60_000 });
  const allowed = SOURCES.filter(([k]) => k === "local" ? !!local.data?.enabled : !config.data || config.data.import_sources.includes((k === "zip" ? "archive" : k) as ImportSource));
  const [picked, setSource] = useState<Source>("folder");
  const source: Source = allowed.some(([k]) => k === picked) ? picked : (allowed[0]?.[0] ?? picked);
  const [analysis, setAnalysis] = useState<AnalysisEnvelope | null>(null);
  const [saved, setSaved] = useState<Result | null>(null);
  const [confirming, setConfirming] = useState(false);

  const showResult = (a: AnalysisEnvelope) => {
    setSaved(null);
    setAnalysis(a);
    toast.success("Analysis ready. Nothing has been saved.");
    setTimeout(() => document.getElementById("scan-result")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
  };
  const run = useMutation({
    mutationFn: async (input: { files?: CodeFile[]; zip?: File; provider?: RepoProvider; repo?: { repo: string; ref?: string; path?: string }; local?: { path: string; restore: boolean } }) => {
      if (input.local) return api<AnalysisEnvelope>("/analyze/local", { body: { ...input.local, project: target } });
      if (input.files) return api<AnalysisEnvelope>("/analyze", { body: { files: input.files, project: target } });
      if (input.zip) {
        const fd = new FormData();
        fd.append("file", input.zip);
        if (target) fd.append("project", target);
        return api<AnalysisEnvelope>("/analyze/archive", { body: fd });
      }
      const body = input.repo!;
      return input.provider === "git"
        ? api<AnalysisEnvelope>("/analyze/git", { body: { url: body.repo, ref: body.ref, path: body.path, project: target } })
        : api<AnalysisEnvelope>(`/analyze/${input.provider}`, { body: { ...body, project: target } });
    },
    onSuccess: showResult,
  });
  const save = useMutation({
    mutationFn: () => api<Result>(`/analysis/${analysis!.analysis_id}/save`, { method: "POST" }),
    onSuccess: (r) => {
      setConfirming(false);
      setAnalysis(null);
      setSaved(r);
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: ["project"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
      toast.success(`Saved: ${r.projects.length} project ${r.projects.length === 1 ? "entry" : "entries"} and ${r.articles.length} documents`);
      setTimeout(() => document.getElementById("scan-result")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not save"),
  });
  const discard = async () => {
    if (!analysis) return;
    try { await api(`/analysis/${analysis.analysis_id}`, { method: "DELETE" }); } catch { /* already expired */ }
    setAnalysis(null);
    toast("Analysis discarded. Nothing was saved.");
  };
  const pdf = async () => {
    if (!analysis) return;
    try { await download(`/analysis/${analysis.analysis_id}/report.pdf`, `${analysis.result.name}-analysis.pdf`); }
    catch (e) { toast.error(e instanceof Error ? e.message : "Could not create the PDF"); }
  };

  const p = project.data;
  const a = analysis;
  return (
    <AppShell>
      {p ? (
        <PageHeader
          eyebrow={isNew ? "Project created · step 2 of 2" : "Bring your own codebase"}
          title={<span className="inline-flex flex-wrap items-center gap-3">Add code to {p.name} <FrameworkBadge framework={p.framework} system={p.system} /></span>}
          description="Select the folder that holds this project's solution. DevAtlas analyses it in memory first; you decide whether to save it to this project."
          actions={<Link to={`/projects/${p.slug}`}><Button variant="ghost">{isNew ? "Skip for now" : "Back to project"} <ArrowRight /></Button></Link>}
        />
      ) : (
        <PageHeader
          eyebrow="Bring your own codebase"
          title="Analyse a .NET codebase"
          description="Read a solution from a folder, a zip, or a GitHub, Bitbucket or other Git repository. The analysis runs in memory: review it, download a PDF report, and only save it to the knowledge base if you choose to."
        />
      )}

      <div className="mb-6 flex max-w-full flex-wrap gap-1 rounded-xl border border-border bg-card p-1 shadow-soft sm:w-fit" role="group" aria-label="Source">
        {allowed.map(([k, label, Icon]) => (
          <button key={k} type="button" aria-pressed={source === k} onClick={() => setSource(k)}
            className={cn("inline-flex h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-4 text-[13.5px] font-medium transition-colors", source === k ? "bg-accent text-primary shadow-sm" : "text-muted-foreground hover:text-foreground")}>
            <Icon className="h-4 w-4" aria-hidden />{label}
          </button>
        ))}
      </div>

      <div className="grid gap-5 xl:grid-cols-[1fr_320px] [&>*]:min-w-0">
        <Card className="p-6">
          {(source === "folder" || source === "zip") && (
            <FolderZipPicker key={source} mode={source} busy={run.isPending} maxZipBytes={MAX_ZIP} onAnalyse={(i) => run.mutate(i)}
              analyseLabel="Analyse (nothing is saved)" />
          )}
          {source === "local" && local.data && <LocalSolution config={local.data} busy={run.isPending} onAnalyse={(b) => run.mutate({ local: b })} />}
          {(source === "github" || source === "bitbucket" || source === "git") && (
            <RepoIngest key={source} provider={source} busy={run.isPending} onSubmit={(body) => run.mutate({ provider: source, repo: body })} />
          )}
        </Card>
        <WhatGetsRead />
      </div>

      <div id="scan-result" className="mt-8 scroll-mt-20">
        {run.isError && <ErrorBanner error={run.error} />}
        {a && (
          <AnalysisReport
            r={a.result}
            banner={<><span className="font-semibold">Analysis only. Nothing has been saved.</span> <span className="text-muted-foreground">
              {a.can_save ? `Review it, download the PDF, then save it to the knowledge base if you want. It is kept for ${Math.round(a.expires_in / 60)} minutes.`
                : "Download the PDF report. Saving to the knowledge base needs a maintainer or owner; ask one for access on the Team page."}</span></>}
            actions={<>
              <Button variant="secondary" onClick={pdf}><Download /> PDF report</Button>
              {a.can_save && <Button onClick={() => setConfirming(true)}><Save /> Save to knowledge base</Button>}
              <Button variant="ghost" onClick={discard}><Trash2 /> Discard</Button>
            </>}
          />
        )}
        {saved && (
          <IngestResult r={saved} footer={p && <Link to={`/projects/${p.slug}`}><Button><SystemDot system={p.system} label={false} /> Open {p.name} <ArrowRight /></Button></Link>} />
        )}
      </div>

      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent title="Save this analysis to the knowledge base?" description="Everyone signed in to DevAtlas will be able to read what is saved.">
          {a && (
            <div className="space-y-4 text-sm">
              <ul className="list-disc space-y-1.5 pl-5">
                <li>{p ? <>Fill in <strong>{p.name}</strong>{a.result.projects.length > 1 ? ` and add ${a.result.projects.length} detected projects` : ""}</> : <>Create or update {a.result.projects.length} project{a.result.projects.length === 1 ? "" : "s"}: {a.result.projects.map((x) => x.name).join(", ")}</>}</li>
                <li>Write {a.result.docs_preview.length} generated documents, marked IMPORTED</li>
                <li>Store the code map: {a.result.code.stats.types} classes and {a.result.code.stats.methods} methods (names, signatures and links only, never method bodies)</li>
                <li>Record the import in the audit log under your name</li>
              </ul>
              <p className="text-[12.5px] text-muted-foreground">Re-importing later replaces the code map and updates these documents in place.</p>
              <div className="flex justify-end gap-2 pt-1">
                <Button variant="secondary" onClick={() => setConfirming(false)}>Cancel</Button>
                <Button onClick={() => save.mutate()} loading={save.isPending}><Save /> Yes, save it</Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </AppShell>
  );
}
