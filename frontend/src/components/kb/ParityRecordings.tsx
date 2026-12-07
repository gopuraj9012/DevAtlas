import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Radio, Shield, Trash2, Upload } from "lucide-react";
import { api, type MigrationPlan, type ParityRecording, type RecorderRules, type RecordingSummary } from "@/lib/api";
import { timeAgo } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Label } from "@/components/ui/input";
import { Pill } from "@/components/kb/Bits";

const lines = (v: string) => v.split("\n").map((s) => s.trim()).filter(Boolean);

function Statuses({ s }: { s: Record<string, number> }) {
  const keys = Object.keys(s).sort();
  if (!keys.length) return <span className="text-muted-foreground">–</span>;
  return <>{keys.map((k) => <span key={k} className={k.startsWith("2") || k.startsWith("3") ? "mr-1.5" : "mr-1.5 text-red-600"}>{k}×{s[k]}</span>)}</>;
}

function SqlCell({ s }: { s?: NonNullable<RecordingSummary["entries"][number]["sql"]> }) {
  if (!s || (!s.old.length && !s.new.length && !s.expected.length)) return <span className="text-muted-foreground">–</span>;
  const diff = s.only_old.length + s.only_new.length;
  return (
    <div className="space-y-0.5">
      {(s.old.length > 0 || s.new.length > 0) && <div>{Math.max(s.old.length, s.new.length)} objects{diff ? <span className="text-red-600"> · {diff} differ</span> : s.old.length && s.new.length ? <span className="text-emerald-600"> · same</span> : null}</div>}
      {s.only_old.length > 0 && <div className="text-red-600" title="Used by the old app, not by the new one">old only: {s.only_old.join(", ")}</div>}
      {s.only_new.length > 0 && <div className="text-red-600" title="Used by the new app, not by the old one">new only: {s.only_new.join(", ")}</div>}
      {s.unexpected.length > 0 && <div className="text-amber-600" title="Not in the code map's database surface for this entry point">not in the code map: {s.unexpected.join(", ")}</div>}
      {s.not_seen.length > 0 && <div className="text-muted-foreground" title="In the code map, never seen in the recordings">not seen: {s.not_seen.join(", ")}</div>}
    </div>
  );
}

function RulesDialog({ plan, onClose }: { plan: MigrationPlan; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["migration", "recorder", plan.id], queryFn: () => api<{ rules: RecorderRules; defaults: RecorderRules }>(`/migration/plans/${plan.id}/recorder`) });
  const [form, setForm] = useState<Record<keyof RecorderRules, string> | null>(null);
  const r = q.data?.rules;
  const f = form ?? (r ? { mask_headers: r.mask_headers.join("\n"), mask_fields: r.mask_fields.join("\n"), mask_patterns: r.mask_patterns.join("\n") } : null);
  const save = useMutation({
    mutationFn: () => api(`/migration/plans/${plan.id}/recorder`, { method: "PUT", body: { mask_headers: lines(f!.mask_headers), mask_fields: lines(f!.mask_fields), mask_patterns: lines(f!.mask_patterns) } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success("Mask rules saved. Run the recorder step again to put them in the apps' settings."); onClose(); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not save the rules"),
  });
  const reset = () => q.data && setForm({ mask_headers: q.data.defaults.mask_headers.join("\n"), mask_fields: q.data.defaults.mask_fields.join("\n"), mask_patterns: q.data.defaults.mask_patterns.join("\n") });
  const box = (key: keyof RecorderRules, label: string, help: string) => (
    <div><Label htmlFor={`mask-${key}`}>{label}</Label>
      <textarea id={`mask-${key}`} value={f?.[key] ?? ""} onChange={(e) => setForm({ ...f!, [key]: e.target.value })} rows={5}
        className="w-full rounded-lg border border-input bg-background px-2 py-1.5 font-mono text-[12px]" />
      <p className="text-[11.5px] text-muted-foreground">{help}</p></div>
  );
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Personal data masking" description="The recorder masks these before it writes a line, and DevAtlas masks them again on import. One entry per line." className="max-h-[90vh] w-[min(94vw,640px)] overflow-y-auto">
        {f ? (
          <div className="space-y-3">
            {box("mask_headers", "Headers", "Header names whose whole value is replaced by ***.")}
            {box("mask_fields", "Fields", "Query, form and JSON field names. A field is masked when its name contains an entry (case and _ - . ignored), so password also masks ConfirmPassword.")}
            {box("mask_patterns", "Value patterns", "Regular expressions replaced by *** in any text: bodies, headers and query values (e-mail addresses and card numbers by default).")}
            <div className="flex gap-2"><Button variant="secondary" onClick={reset}>Use the defaults</Button>
              <Button className="ml-auto" variant="secondary" onClick={onClose}>Cancel</Button>
              <Button onClick={() => save.mutate()} disabled={save.isPending}><Shield /> Save rules</Button></div>
          </div>
        ) : <p className="text-[13px] text-muted-foreground">Loading…</p>}
      </DialogContent>
    </Dialog>
  );
}

function RecordingList({ plan, entry, onClose }: { plan: MigrationPlan; entry: { id: string | null; label: string }; onClose: () => void }) {
  const qs = entry.id ? `entry_id=${encodeURIComponent(entry.id)}` : "unmatched=true";
  const list = useQuery({ queryKey: ["migration", "recordings", plan.id, entry.id], queryFn: () => api<ParityRecording[]>(`/migration/plans/${plan.id}/recordings?${qs}&limit=200`) });
  const [open, setOpen] = useState<string | null>(null);
  const one = useQuery({ queryKey: ["migration", "recording", open], queryFn: () => api<ParityRecording>(`/migration/recordings/${open}`), enabled: !!open });
  const r = one.data;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={entry.id ? entry.label : "Requests that match no entry point"} description="Masked request and response pairs, newest first." className="max-h-[90vh] w-[min(94vw,980px)] overflow-y-auto">
        <div className="grid gap-3 md:grid-cols-[320px_1fr]">
          <ul className="max-h-[60vh] space-y-1 overflow-auto text-[12.5px]">
            {(list.data ?? []).map((x) => (
              <li key={x.id}><button onClick={() => setOpen(x.id)} className={`w-full rounded-md border px-2 py-1.5 text-left ${open === x.id ? "border-primary bg-primary/5" : "border-border hover:bg-secondary/40"}`}>
                <Pill tone={x.side === "old" ? "amber" : "violet"}>{x.side}</Pill> <span className="font-mono">{x.method} {x.path}{x.query ?? ""}</span>
                <div className="text-[11.5px] text-muted-foreground">{x.status} · {x.duration_ms ?? "–"} ms · {x.at ? timeAgo(x.at) : ""}{x.matched_by ? ` · matched by ${x.matched_by.replace("_", " ")}` : ""}</div>
              </button></li>))}
            {list.data && !list.data.length && <li className="text-muted-foreground">Nothing recorded.</li>}
          </ul>
          <div className="min-w-0 text-[12.5px]">
            {!open && <p className="text-muted-foreground">Pick a request to see it.</p>}
            {r && (["request", "response"] as const).map((part) => (
              <div key={part} className="mb-3">
                <div className="font-medium capitalize">{part}{part === "response" ? ` ${r.status}` : ` ${r.method} ${r.path}${r.query ?? ""}`}</div>
                <table className="mt-1 w-full font-mono text-[11.5px]"><tbody>{Object.entries(r[part]?.headers ?? {}).map(([k, v]) => <tr key={k}><td className="pr-2 align-top text-muted-foreground">{k}</td><td className="break-all">{v}</td></tr>)}</tbody></table>
                {r[part]?.body && <pre className="mt-1 max-h-[260px] overflow-auto whitespace-pre-wrap break-all rounded-md bg-secondary/50 p-2 text-[11.5px]">{r[part]!.body}</pre>}
                {r[part]?.truncated && <p className="text-[11.5px] text-muted-foreground">Body cut at the recorder's MaxBodyBytes.</p>}
              </div>))}
            {r && (r.sql ?? []).length > 0 && (
              <div><div className="font-medium">SQL ({r.sql!.length})</div>
                <ol className="mt-1 list-decimal space-y-1 pl-5 font-mono text-[11.5px]">{r.sql!.map((q, i) => (
                  <li key={i}><span className="whitespace-pre-wrap break-all">{q.text}</span>
                    <div className="font-sans text-muted-foreground">{q.type === "StoredProcedure" ? "procedure · " : ""}{q.objects.join(", ") || "no tables"}{q.ms != null ? ` · ${q.ms} ms` : ""}</div></li>))}</ol></div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ParityRecordings({ plan, canEdit }: { plan: MigrationPlan; canEdit: boolean }) {
  const qc = useQueryClient();
  const sum = useQuery({ queryKey: ["migration", "recordings-summary", plan.id], queryFn: () => api<RecordingSummary>(`/migration/plans/${plan.id}/recordings/summary`) });
  const file = useRef<HTMLInputElement>(null);
  const [rules, setRules] = useState(false);
  const [entry, setEntry] = useState<{ id: string | null; label: string } | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const upload = useMutation({
    mutationFn: async (f: File) => api<{ imported: number; duplicates: number; skipped: number; sides: Record<string, number> }>(`/migration/plans/${plan.id}/recordings`, { body: { content: await f.text(), file_name: f.name } }),
    onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success(`${d.imported} recordings imported (old app ${d.sides.old}, new app ${d.sides.new})${d.duplicates ? `, ${d.duplicates} already there` : ""}${d.skipped ? `, ${d.skipped} lines skipped` : ""}`); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Import failed"),
  });
  const clear = useMutation({
    mutationFn: () => api<{ removed: number }>(`/migration/plans/${plan.id}/recordings`, { method: "DELETE" }),
    onSuccess: (d) => { setConfirmClear(false); qc.invalidateQueries({ queryKey: ["migration"] }); toast.success(`${d.removed} recordings removed`); },
  });
  const s = sum.data;
  const unmatched = s ? s.unmatched.old + s.unmatched.new : 0;
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div><h2 className="flex items-center gap-1.5 font-semibold"><Radio className="h-4 w-4" /> Request recordings</h2>
          <p className="max-w-[760px] text-[12.5px] text-muted-foreground">Real request and response pairs per entry point, from the old app (through the generated YARP recorder) and from the .NET 10 app (recorder middleware). Run the <span className="font-medium">Add the request recorder</span> step, start both apps in a test environment with recording on, use them, then import the <span className="font-mono">parity-recordings/*.jsonl</span> files here. Each line can carry the SQL the request ran (the .NET 10 app records its own; the old app's comes from the Extended Events export). Personal data is masked before it is written.</p></div>
        <div className="ml-auto flex gap-2">
          <Button variant="secondary" onClick={() => setRules(true)} disabled={!canEdit}><Shield /> Masking</Button>
          {canEdit && <>
            <input ref={file} type="file" accept=".jsonl,.json,.txt" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
            <Button onClick={() => file.current?.click()} disabled={upload.isPending}><Upload /> {upload.isPending ? "Importing…" : "Import recordings"}</Button>
          </>}
        </div>
      </div>
      {s && s.total > 0 ? (
        <>
          <p className="mt-3 text-[12.5px]">{s.total} recordings. {s.covered_both} of {s.entry_points} entry points recorded on both old and new, {s.recorded_any} on at least one side.
            {(s.sql_events ?? 0) > 0 && <> {s.sql_events} old-app SQL statements imported{s.sql_unlinked ? `, ${s.sql_unlinked} not linked to a request (import the matching old-app recordings)` : ""}.</>}
            {unmatched > 0 && <> <button className="text-primary underline-offset-2 hover:underline" onClick={() => setEntry({ id: null, label: "" })}>{unmatched} match no entry point</button></>}
            {canEdit && <button className="ml-2 text-[12px] text-muted-foreground hover:text-red-600" onClick={() => setConfirmClear(true)}><Trash2 className="inline h-3 w-3" /> Clear</button>}</p>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[640px] text-[13px]">
              <thead className="border-y border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground"><tr><th className="px-3 py-2 font-medium">Entry point</th><th className="px-3 py-2 font-medium">Old app</th><th className="px-3 py-2 font-medium">New app</th><th className="px-3 py-2 font-medium">SQL</th><th className="px-3 py-2 font-medium">Last</th></tr></thead>
              <tbody>{s.entries.map((e) => (
                <tr key={e.entry_id} onClick={() => (e.old || e.new) && setEntry({ id: e.entry_id, label: e.label })} className={`border-b border-border/60 last:border-0 ${e.old || e.new ? "cursor-pointer hover:bg-secondary/40" : "text-muted-foreground"}`}>
                  <td className="px-3 py-2">{e.label}<div className="font-mono text-[11.5px] text-muted-foreground">{e.route}</div></td>
                  <td className="px-3 py-2 text-[12.5px]">{e.old ? <>{e.old} · <Statuses s={e.statuses.old} /></> : <span className="text-muted-foreground">none</span>}</td>
                  <td className="px-3 py-2 text-[12.5px]">{e.new ? <>{e.new} · <Statuses s={e.statuses.new} /></> : <span className="text-muted-foreground">none</span>}</td>
                  <td className="px-3 py-2 text-[12px]"><SqlCell s={e.sql} /></td>
                  <td className="px-3 py-2 text-[12.5px]">{e.last_at ? timeAgo(e.last_at) : "–"}</td>
                </tr>))}</tbody>
            </table>
          </div>
        </>
      ) : <p className="mt-3 text-[12.5px] text-muted-foreground">No recordings yet.</p>}
      {rules && <RulesDialog plan={plan} onClose={() => setRules(false)} />}
      {entry && <RecordingList plan={plan} entry={entry} onClose={() => setEntry(null)} />}
      <Dialog open={confirmClear} onOpenChange={setConfirmClear}>
        <DialogContent title="Remove all recordings of this plan?" description="The imported recordings are deleted from DevAtlas. The .jsonl files on disk are not touched, so you can import them again.">
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirmClear(false)}>Cancel</Button><Button onClick={() => clear.mutate()} disabled={clear.isPending}><Trash2 /> Remove</Button></div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
