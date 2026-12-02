import { useRef, useState } from "react";
import { AlertTriangle, FileArchive, FolderOpen, ScanSearch } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { MicroLabel } from "./Bits";

export type CodeFile = { path: string; content: string };

const EXT = [".cs", ".csproj", ".sln", ".slnx", ".svc", ".sqlproj", ".edmx", ".dbml", ".asp", ".inc", ".asa", ".config", ".json", ".cshtml", ".vbhtml", ".razor", ".aspx", ".ascx", ".asax", ".master", ".asmx", ".ashx",
  ".sql", ".md", ".xml", ".vb", ".vbproj", ".props", ".targets", ".js"];
const VENDOR_JS = /(\.min\.js$|^(jquery|bootstrap|modernizr|respond|knockout|angular|react|vue|popper|moment|lodash|underscore|select2|datatables|kendo|globalize|_references|microsoft|webforms|webuivalidation|gridview|menustandards|smartnav|focus|treeview|detailsview)[\w.-]*\.js$)/i;
const VENDOR_DIRS = new Set(["lib", "vendor", "plugins"]);
const SKIP = new Set(["bin", "obj", "node_modules", ".git", "packages", "dist", "build", ".vs"]);
const MAX_FILE = 400 * 1024;

export interface FolderScan {
  folder: string; files: CodeFile[]; skipped: number; tooBig: boolean; bytes: number; csFiles: number; solutions: string[]; projects: string[];
}

export async function readFolder(list: FileList, maxFiles = 6000, maxBytes = 7.5 * 1024 * 1024): Promise<FolderScan> {
  const files: CodeFile[] = [];
  let bytes = 0, skipped = 0, tooBig = false;
  const all = Array.from(list);
  const first = (all[0] as File & { webkitRelativePath?: string })?.webkitRelativePath ?? "";
  for (const f of all) {
    const path = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name;
    const parts = path.split("/");
    const ext = f.name.includes(".") ? f.name.slice(f.name.lastIndexOf(".")).toLowerCase() : "";
    const vendor = ext === ".js" && (VENDOR_JS.test(f.name) || parts.slice(0, -1).some((p) => VENDOR_DIRS.has(p.toLowerCase())));
    if (parts.slice(0, -1).some((p) => SKIP.has(p.toLowerCase())) || !EXT.includes(ext) || f.size > (ext === ".edmx" || ext === ".sql" ? 3 * 1024 * 1024 : MAX_FILE) || vendor) { skipped++; continue; }
    if (files.length >= maxFiles || bytes + f.size > maxBytes) { tooBig = true; skipped++; continue; }
    files.push({ path, content: await f.text() });
    bytes += f.size;
  }
  const lower = (p: string) => p.toLowerCase();
  return {
    folder: first.split("/")[0] || "Selected folder", files, skipped, tooBig, bytes,
    csFiles: files.filter((f) => lower(f.path).endsWith(".cs")).length,
    solutions: files.filter((f) => lower(f.path).endsWith(".sln")).map((f) => f.path),
    projects: files.filter((f) => /\.(cs|vb)proj$/.test(lower(f.path))).map((f) => f.path),
  };
}

export function Tile({ value, label }: { value: number | string; label: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-border bg-card px-4 py-3">
      <div className="truncate font-mono text-xl font-semibold">{value}</div>
      <div className="micro-label mt-0.5">{label}</div>
    </div>
  );
}

export function WhatGetsRead({ footer }: { footer?: string }) {
  const rows: [string, string][] = [
    ["*.sln, *.csproj", "frameworks, packages, references"],
    ["*.cs", "classes, methods, callers, data access, risks"],
    ["*.aspx, *.cshtml", "Web Forms and MVC views"],
    ["*.master, *.ascx, *.razor, *.js", "layouts, user controls, components and your own AJAX calls"],
    ["*.sql", "stored procedures kept in the repo"],
    ["*.config, appsettings.json", "configuration shape"],
  ];
  return (
    <Card className="p-5 xl:sticky xl:top-20 xl:self-start">
      <MicroLabel className="mb-3">What gets read</MicroLabel>
      <ul className="space-y-2.5 text-[13.5px]">
        {rows.map(([globs, what]) => <li key={globs}><code className="font-mono text-[12.5px]">{globs}</code> <span className="text-muted-foreground">— {what}</span></li>)}
      </ul>
      <div className="mt-4 border-t border-border pt-4 text-[12.5px] text-muted-foreground">
        {footer ?? "bin, obj, packages and vendor scripts are skipped. Analysis runs in memory and saves nothing until you confirm."}
      </div>
    </Card>
  );
}

/**
 * Pick a folder or a zip, review what was found, then press Analyse.
 * Nothing is sent until the button is pressed.
 */
export function FolderZipPicker({ mode, busy, onAnalyse, maxFiles, maxBytes, maxZipBytes, analyseLabel = "Analyse code", note }: {
  mode: "folder" | "zip"; busy: boolean; onAnalyse: (input: { files?: CodeFile[]; zip?: File }) => void;
  maxFiles?: number; maxBytes?: number; maxZipBytes: number; analyseLabel?: string; note?: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  const [reading, setReading] = useState(false);
  const [scan, setScan] = useState<FolderScan | null>(null);
  const [zip, setZip] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);

  async function onPick(list: FileList | null) {
    if (!list?.length) return;
    setReading(true);
    try { setScan(await readFolder(list, maxFiles, maxBytes)); } finally { setReading(false); if (input.current) input.current.value = ""; }
  }
  function onZip(file?: File) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) { toast.error("Pick a .zip file"); return; }
    if (file.size > maxZipBytes) { toast.error(`Zip files are limited to ${Math.round(maxZipBytes / 1024 / 1024)} MB here.`); return; }
    setZip(file);
    if (zipInput.current) zipInput.current.value = "";
  }
  const clear = () => { setScan(null); setZip(null); };

  if (mode === "zip") {
    return (
      <div className="space-y-5">
        <div onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); onZip(e.dataTransfer.files[0]); }}
          className={cn("flex flex-col items-center gap-3 rounded-xl border-[1.5px] border-dashed px-6 py-8 text-center transition-colors", dragging ? "border-primary bg-accent/50" : "border-border")}>
          <FileArchive className="h-8 w-8 text-primary" aria-hidden />
          <p className="max-w-md text-sm text-muted-foreground">Drop a <code className="inline-code">.zip</code> of the repository here, or choose one. A GitHub or Bitbucket “Download ZIP” works as is. Up to {Math.round(maxZipBytes / 1024 / 1024)} MB.</p>
          <input ref={zipInput} type="file" accept=".zip,application/zip" className="sr-only" onChange={(e) => onZip(e.target.files?.[0])} />
          <Button variant={zip ? "secondary" : "primary"} onClick={() => zipInput.current?.click()} disabled={busy}><FileArchive /> {zip ? "Choose another .zip" : "Choose a .zip file"}</Button>
        </div>
        {zip && (
          <div className="animate-fade-up space-y-4">
            <div className="grid gap-3 sm:grid-cols-2"><Tile value={zip.name} label="Archive" /><Tile value={`${(zip.size / 1024 / 1024).toFixed(1)} MB`} label="Size" /></div>
            <div className="flex flex-wrap items-center gap-3 border-t border-border pt-5">
              <Button size="lg" onClick={() => onAnalyse({ zip })} loading={busy}><ScanSearch /> {busy ? "Analysing…" : analyseLabel}</Button>
              <Button variant="ghost" onClick={clear} disabled={busy}>Clear</Button>
              {note && <span className="text-[12.5px] text-muted-foreground">{note}</span>}
            </div>
          </div>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-4">
        <input ref={input} type="file" className="sr-only" onChange={(e) => onPick(e.target.files)} {...({ webkitdirectory: "", directory: "" } as Record<string, string>)} multiple data-testid="folder-input" />
        <Button size="lg" onClick={() => input.current?.click()} loading={reading} disabled={busy}>
          <FolderOpen /> {reading ? "Reading files…" : scan ? "Select another folder" : "Select project folder"}
        </Button>
        {scan && <span className="font-mono text-[13px] text-muted-foreground">{scan.folder}</span>}
      </div>
      {!scan && !reading && <p className="text-sm text-muted-foreground">Pick the folder that contains your <code className="inline-code">.sln</code>. You'll see what was found before anything is analysed. Your browser may ask you to confirm.</p>}
      {scan && (
        <div className="animate-fade-up space-y-4">
          <div className="grid gap-3 sm:grid-cols-3"><Tile value={scan.files.length} label="Files" /><Tile value={scan.csFiles} label="C# files" /><Tile value={scan.projects.length} label="Projects" /></div>
          <p className="text-[13px] text-muted-foreground">
            {scan.skipped} files skipped (bin, obj, node_modules, binaries, vendor scripts and non-.NET files).
            {scan.tooBig && ` The folder is larger than this page allows (${maxFiles ?? 6000} files / ${(((maxBytes ?? 7.5 * 1024 * 1024)) / 1024 / 1024).toFixed(0)} MB), so the rest was left out. Pick a sub-folder${maxFiles && maxFiles < 1000 ? ", or sign in for larger codebases" : ""}.`}
          </p>
          {scan.solutions.length + scan.projects.length > 0 ? (
            <div className="rounded-xl border border-border p-4">
              <MicroLabel className="mb-2">Solution and project files found</MicroLabel>
              <ul className="max-h-48 space-y-1 overflow-y-auto font-mono text-[12.5px]">{[...scan.solutions, ...scan.projects].map((f) => <li key={f} className="break-all">{f}</li>)}</ul>
            </div>
          ) : (
            <div className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning/5 px-4 py-3 text-[13px]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />No .csproj or .vbproj was found in this folder, so there is nothing to analyse. Pick the folder that contains the solution.
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3 border-t border-border pt-5">
            <Button size="lg" onClick={() => onAnalyse({ files: scan.files })} loading={busy} disabled={scan.projects.length === 0}><ScanSearch /> {busy ? "Analysing…" : analyseLabel}</Button>
            <Button variant="ghost" onClick={clear} disabled={busy}>Clear</Button>
            {note && <span className="text-[12.5px] text-muted-foreground">{note}</span>}
          </div>
        </div>
      )}
    </div>
  );
}
