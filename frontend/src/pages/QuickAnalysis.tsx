import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowRight, Download, FileArchive, FolderUp, Lock, RotateCcw, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { api, download, type AnalysisEnvelope, type AuthConfig } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyPanel, ErrorBanner } from "@/components/kb/Bits";
import { AnalysisReport } from "@/components/kb/AnalysisReport";
import { FolderZipPicker, WhatGetsRead, type CodeFile } from "@/components/kb/CodePicker";

const MAX_FILES = 400;
const MAX_BYTES = 4 * 1024 * 1024;
const MAX_ZIP = 5 * 1024 * 1024;

/** Public: analyse a small application without signing in. Nothing is ever saved. */
export default function QuickAnalysis() {
  const { user } = useAuth();
  const config = useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/auth/config"), staleTime: 60_000 });
  const [mode, setMode] = useState<"folder" | "zip">("folder");
  const [result, setResult] = useState<AnalysisEnvelope | null>(null);
  const run = useMutation({
    mutationFn: (input: { files?: CodeFile[]; zip?: File }) => {
      if (input.files) return api<AnalysisEnvelope>("/public/analyze", { body: { files: input.files } });
      const fd = new FormData();
      fd.append("file", input.zip!);
      return api<AnalysisEnvelope>("/public/analyze/archive", { body: fd });
    },
    onSuccess: (r) => {
      setResult(r);
      setTimeout(() => document.getElementById("quick-result")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
    },
  });
  const pdf = async () => {
    if (!result) return;
    try { await download(`/public/analysis/${result.analysis_id}/report.pdf`, `${result.result.name}-analysis.pdf`); }
    catch (e) { toast.error(e instanceof Error ? e.message : "Could not create the PDF"); }
  };

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-border bg-background/95 px-4 backdrop-blur sm:px-8">
        <Link to="/" className="flex items-center gap-2.5" aria-label="DevAtlas home">
          <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-primary text-sm font-bold text-primary-foreground">D</span>
          <span className="font-bold tracking-tight">DevAtlas</span>
        </Link>
        <span className="hidden text-[13px] text-muted-foreground sm:inline">· Quick analysis</span>
        <div className="ml-auto">
          {user ? <Link to="/ingest"><Button size="sm" variant="secondary">Open full analysis <ArrowRight /></Button></Link>
            : <Link to="/login"><Button size="sm" variant="secondary">Sign in for larger apps <ArrowRight /></Button></Link>}
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1200px] flex-1 px-4 py-8 sm:px-8">
        <div className="mb-8">
          <div className="text-[12px] font-semibold uppercase tracking-widest text-primary">No sign-in · nothing saved</div>
          <h1 className="mt-2 text-[32px] font-bold leading-tight tracking-[-0.02em]">Analyse a small .NET application</h1>
          <p className="mt-2 max-w-3xl text-[15px] text-muted-foreground">
            Pick a folder or a zip of a small solution. DevAtlas maps its projects, classes, methods, callers, views and AJAX calls and flags risk patterns,
            then gives you a PDF report. The code and the results are never stored; they are dropped after 30 minutes or when you close this page.
          </p>
          <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[12.5px] text-muted-foreground">
            <span className="inline-flex items-center gap-1.5"><ShieldCheck className="h-3.5 w-3.5 text-success" />Up to {MAX_FILES} source files / {MAX_BYTES / 1024 / 1024} MB, or a {MAX_ZIP / 1024 / 1024} MB zip</span>
            <span className="inline-flex items-center gap-1.5"><Lock className="h-3.5 w-3.5" />Larger codebases, Git repositories and saving to the knowledge base need sign-in</span>
          </div>
        </div>

        {config.data && !config.data.public_analysis ? (
          <EmptyPanel icon={Lock} title="Quick analysis is turned off" text="An owner has switched off analysis without sign-in. Sign in to analyse code." action={<Link to="/login"><Button>Sign in</Button></Link>} />
        ) : (
          <>
            <div className="mb-6 flex w-fit gap-1 rounded-xl border border-border bg-card p-1 shadow-soft" role="group" aria-label="Source">
              {([["folder", "Upload a folder", FolderUp], ["zip", "Zip file", FileArchive]] as const).map(([k, label, Icon]) => (
                <button key={k} type="button" aria-pressed={mode === k} onClick={() => setMode(k)}
                  className={cn("inline-flex h-9 items-center gap-1.5 rounded-lg px-4 text-[13.5px] font-medium transition-colors", mode === k ? "bg-accent text-primary shadow-sm" : "text-muted-foreground hover:text-foreground")}>
                  <Icon className="h-4 w-4" aria-hidden />{label}
                </button>
              ))}
            </div>
            <div className="grid gap-5 xl:grid-cols-[1fr_320px] [&>*]:min-w-0">
              <Card className="p-6">
                <FolderZipPicker key={mode} mode={mode} busy={run.isPending} maxFiles={MAX_FILES} maxBytes={MAX_BYTES} maxZipBytes={MAX_ZIP}
                  onAnalyse={(i) => run.mutate(i)} analyseLabel="Analyse" note="Nothing is saved." />
              </Card>
              <WhatGetsRead footer="Runs in memory on the DevAtlas server and is never written to the database. bin, obj, packages and vendor scripts are skipped." />
            </div>
            <div id="quick-result" className="mt-8 scroll-mt-20">
              {run.isError && <ErrorBanner error={run.error} />}
              {result && (
                <AnalysisReport
                  r={result.result}
                  banner={<><span className="font-semibold">Nothing was saved.</span> <span className="text-muted-foreground">Download the PDF to keep this report. It is available for {Math.round(result.expires_in / 60)} minutes.</span></>}
                  actions={<>
                    <Button onClick={pdf}><Download /> Download PDF report</Button>
                    <Button variant="ghost" onClick={() => { setResult(null); run.reset(); }}><RotateCcw /> Start over</Button>
                  </>}
                />
              )}
            </div>
          </>
        )}
      </main>
      <footer className="flex h-7 shrink-0 items-center gap-2 overflow-hidden whitespace-nowrap bg-foreground px-4 font-mono text-[11px] text-background/70">
        <span className="h-1.5 w-1.5 rounded-full bg-primary" aria-hidden /> DEVATLAS v2.4 · quick analysis · nothing is stored
      </footer>
    </div>
  );
}
