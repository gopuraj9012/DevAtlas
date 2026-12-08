import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { GitCompare, Play, Settings2 } from "lucide-react";
import { api, type MigrationPlan, type ParityReplay, type ParityResult, type ParitySettings } from "@/lib/api";
import { timeAgo } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { Pill } from "@/components/kb/Bits";

const lines = (v: string) => v.split("\n").map((s) => s.trim()).filter(Boolean);
const live = (r?: ParityReplay) => !!r && (r.status === "queued" || r.status === "running");
const CHECK: Record<string, string> = { status: "status", headers: "headers", body: "body", sql: "SQL", visual: "screenshot" };

function SettingsDialog({ plan, onClose }: { plan: MigrationPlan; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["migration", "parity-settings", plan.id], queryFn: () => api<ParitySettings>(`/migration/plans/${plan.id}/parity/settings`) });
  const [f, setF] = useState<{ old_url: string; new_url: string; threshold: string; compare_headers: string; body_patterns: string; ignore_json_paths: string; webforms: string; visual_tolerance: string } | null>(null);
  const s = q.data;
  const form = f ?? (s ? { old_url: s.old_url ?? "", new_url: s.new_url ?? "", threshold: String(s.rules.threshold), compare_headers: s.rules.compare_headers.join("\n"),
    body_patterns: s.rules.body_patterns.join("\n"), ignore_json_paths: s.rules.ignore_json_paths.join("\n"), webforms: s.rules.webforms, visual_tolerance: String(s.rules.visual_tolerance) } : null);
  const save = useMutation({
    mutationFn: () => api(`/migration/plans/${plan.id}/parity/settings`, { method: "PUT", body: { old_url: form!.old_url, new_url: form!.new_url, rules: {
      threshold: Number(form!.threshold) || 95, webforms: form!.webforms, visual_tolerance: Number(form!.visual_tolerance) >= 0 ? Number(form!.visual_tolerance) : 1, compare_headers: lines(form!.compare_headers), body_patterns: lines(form!.body_patterns), ignore_json_paths: lines(form!.ignore_json_paths) } } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["migration"] }); toast.success("Parity settings saved"); onClose(); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not save"),
  });
  const set = (k: keyof NonNullable<typeof form>, v: string) => setF({ ...form!, [k]: v });
  const area = (k: "compare_headers" | "body_patterns" | "ignore_json_paths", label: string, help: string) => (
    <div><Label htmlFor={`par-${k}`}>{label}</Label>
      <textarea id={`par-${k}`} rows={k === "body_patterns" ? 6 : 3} value={form?.[k] ?? ""} onChange={(e) => set(k, e.target.value)} className="w-full rounded-lg border border-input bg-background px-2 py-1.5 font-mono text-[12px]" />
      <p className="text-[11.5px] text-muted-foreground">{help}</p></div>
  );
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Parity settings" description="Where the two apps run in the test environment, and what counts as the same answer." className="max-h-[90vh] w-[min(94vw,680px)] overflow-y-auto">
        {form ? (
          <div className="space-y-3">
            <div><Label htmlFor="par-old">Old app URL</Label><Input id="par-old" value={form.old_url} onChange={(e) => set("old_url", e.target.value)} placeholder="http://localhost:50371" />
              <p className="text-[11.5px] text-muted-foreground">Leave empty to compare the new app with the recorded old responses instead.</p></div>
            <div><Label htmlFor="par-new">New app URL</Label><Input id="par-new" value={form.new_url} onChange={(e) => set("new_url", e.target.value)} placeholder="http://localhost:5090" />
              <p className="text-[11.5px] text-muted-foreground">Replays only go to this machine or to hosts in PARITY_ALLOWED_HOSTS{s && s.allowed_hosts.length ? ` (${s.allowed_hosts.join(", ")})` : ""}.</p></div>
            <div><Label htmlFor="par-th">Green at (% of a route's requests the same)</Label><Input id="par-th" type="number" min={50} max={100} value={form.threshold} onChange={(e) => set("threshold", e.target.value)} className="w-28" /></div>
            <div className="flex flex-wrap gap-4">
              <div><Label htmlFor="par-wf">Web Forms pages</Label>
                <select id="par-wf" value={form.webforms} onChange={(e) => set("webforms", e.target.value)} className="block h-8 rounded-lg border border-input bg-background px-2 text-[12.5px]">
                  <option value="auto">When the old page is Web Forms</option><option value="on">Always</option><option value="off">Never</option></select>
                <p className="max-w-[330px] text-[11.5px] text-muted-foreground">Leaves out ViewState and the other hidden fields, WebResource.axd and postback scripts, generated ids and ctl00$ name prefixes before comparing.</p></div>
              <div><Label htmlFor="par-vt">Screenshot tolerance (% of pixels)</Label><Input id="par-vt" type="number" min={0} max={50} step={0.1} value={form.visual_tolerance} onChange={(e) => set("visual_tolerance", e.target.value)} className="w-28" />
                <p className="max-w-[260px] text-[11.5px] text-muted-foreground">A screenshot comparison passes when no more than this share of the page changed.</p></div>
            </div>
            {area("compare_headers", "Headers to compare", "Other headers (Date, Server, cookies…) are ignored. Location is compared without its host.")}
            {area("body_patterns", "Values to ignore in bodies", "Regular expressions replaced by a placeholder on both sides before comparing: GUIDs, timestamps and dates by default. Add your app's random or time-based values here.")}
            {area("ignore_json_paths", "JSON paths to ignore", "For example $.traceId or $.items[].updatedAt.")}
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => save.mutate()} disabled={save.isPending}>Save</Button></div>
          </div>
        ) : <p className="text-[13px] text-muted-foreground">Loading…</p>}
      </DialogContent>
    </Dialog>
  );
}

function Side({ title, s }: { title: string; s: ParityResult["old"] }) {
  return (
    <div className="min-w-0 flex-1">
      <div className="font-medium">{title}: {s.error ? <span className="text-red-600">{s.error}</span> : <>{s.status} · {s.content_type ?? "no body"} · {s.size ?? 0} bytes{s.ms != null ? ` · ${s.ms} ms` : ""}</>}</div>
      {s.body && <pre className="mt-1 max-h-[220px] overflow-auto whitespace-pre-wrap break-all rounded-md bg-secondary/50 p-2 text-[11px]">{s.body.slice(0, 20000)}</pre>}
    </div>
  );
}

function RouteResults({ plan, replay, route, label, onClose }: { plan: MigrationPlan; replay: string; route: string; label: string; onClose: () => void }) {
  const list = useQuery({ queryKey: ["migration", "parity-results", replay, route], queryFn: () => api<ParityResult[]>(`/migration/plans/${plan.id}/parity?replay_id=${replay}&route=${encodeURIComponent(route)}`) });
  const [open, setOpen] = useState<string | null>(null);
  const one = useQuery({ queryKey: ["migration", "parity-result", open], queryFn: () => api<ParityResult>(`/migration/parity/results/${open}`), enabled: !!open });
  const r = one.data;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={label} description="Each replayed request with the checks it passed or failed." className="max-h-[90vh] w-[min(94vw,1040px)] overflow-y-auto">
        <div className="grid gap-3 md:grid-cols-[300px_1fr]">
          <ul className="max-h-[65vh] space-y-1 overflow-auto text-[12.5px]">{(list.data ?? []).map((x) => (
            <li key={x.id}><button onClick={() => setOpen(x.id)} className={`w-full rounded-md border px-2 py-1.5 text-left ${open === x.id ? "border-primary bg-primary/5" : "border-border hover:bg-secondary/40"}`}>
              <Pill tone={x.equal ? "green" : "red"}>{x.equal ? "same" : "differs"}</Pill> <span className="font-mono">{x.request.method} {x.request.path}{x.request.query ?? ""}</span>
              <div className="text-[11.5px] text-muted-foreground">{Object.entries(x.checks).map(([k, v]) => `${CHECK[k] ?? k} ${v === false ? "✗" : v === null ? "?" : "✓"}`).join(" · ")}</div>
            </button></li>))}</ul>
          <div className="min-w-0 space-y-3 text-[12.5px]">
            {!r && <p className="text-muted-foreground">Pick a request to see the differences.</p>}
            {r && <>
              {r.diffs.length > 0 ? <ul className="space-y-1.5">{r.diffs.map((d, i) => (
                <li key={i}><span className="font-medium">{CHECK[d.check] ?? d.check}:</span> {d.detail}
                  {d.diff && <pre className="mt-1 max-h-[260px] overflow-auto rounded-md bg-secondary/50 p-2 font-mono text-[11px]">{d.diff.split("\n").map((l, j) => <div key={j} className={l.startsWith("+") ? "text-emerald-700" : l.startsWith("-") ? "text-red-700" : ""}>{l}</div>)}</pre>}</li>))}</ul>
                : <p className="text-emerald-700">Same answer from both apps after normalisation.</p>}
              {r.screens && <div>
                <p className="font-medium">Screenshots{r.visual?.changed_pct != null ? `: ${r.visual.changed_pct}% of pixels differ` : ""}</p>
                <div className="mt-1 grid gap-2 sm:grid-cols-3">{(["old", "new", "diff"] as const).map((k) => r.screens![k] && (
                  <a key={k} href={r.screens![k]} target="_blank" rel="noreferrer" className="block"><div className="text-[11.5px] text-muted-foreground">{k === "diff" ? "Changes in red" : k === "old" ? "Old" : "New"}</div>
                    <img src={r.screens![k]} alt={`${k} screenshot`} className="max-h-[360px] w-full rounded-md border border-border object-cover object-top" /></a>))}</div></div>}
              <div className="flex flex-col gap-3 lg:flex-row"><Side title="Old" s={r.old} /><Side title="New" s={r.new} /></div>
            </>}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ParityReplays({ plan, canEdit }: { plan: MigrationPlan; canEdit: boolean }) {
  const qc = useQueryClient();
  const replays = useQuery({ queryKey: ["migration", "replays", plan.id], queryFn: () => api<ParityReplay[]>(`/migration/plans/${plan.id}/parity/replays`),
    refetchInterval: (q) => ((q.state.data ?? []).some(live) ? 1500 : false) });
  const [picked, setPicked] = useState<string | null>(null);
  const current = picked ?? replays.data?.[0]?.id ?? null;
  const detail = useQuery({ queryKey: ["migration", "replay", current], queryFn: () => api<ParityReplay>(`/migration/parity/replays/${current}`), enabled: !!current,
    refetchInterval: (q) => (live(q.state.data) ? 1500 : false) });
  const [settings, setSettings] = useState(false);
  const [unsafe, setUnsafe] = useState(false);
  const [shots, setShots] = useState(false);
  const ps = useQuery({ queryKey: ["migration", "parity-settings", plan.id], queryFn: () => api<ParitySettings>(`/migration/plans/${plan.id}/parity/settings`) });
  const canShoot = !!ps.data?.screenshots && !!ps.data?.old_url;
  const [route, setRoute] = useState<{ id: string; label: string } | null>(null);
  const go = useMutation({
    mutationFn: () => api<ParityReplay>(`/migration/plans/${plan.id}/parity/replays`, { body: { include_unsafe: unsafe, screenshots: shots && canShoot } }),
    onSuccess: (r) => { setPicked(r.id); qc.invalidateQueries({ queryKey: ["migration", "replays", plan.id] }); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not start the replay"),
  });
  const d = detail.data;
  const busy = (replays.data ?? []).some(live);
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div><h2 className="flex items-center gap-1.5 font-semibold"><GitCompare className="h-4 w-4" /> Replay and compare</h2>
          <p className="max-w-[760px] text-[12.5px] text-muted-foreground">Sends each recorded old-app request to the old and the new app in the test environment and compares status, key headers, the body (HTML as tags and text, Web Forms plumbing left out, JSON as data) and the SQL each side used, and optionally screenshots of each page. A route is green when enough of its requests give the same answer. Only GET, HEAD and OPTIONS are replayed unless you allow others.</p></div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button variant="secondary" onClick={() => setSettings(true)} disabled={!canEdit}><Settings2 /> Settings</Button>
          {canEdit && <>
            <label className="flex items-center gap-1.5 text-[12.5px]"><input type="checkbox" checked={unsafe} onChange={(e) => setUnsafe(e.target.checked)} /> Also POST, PUT, DELETE</label>
            <label className="flex items-center gap-1.5 text-[12.5px]" title={canShoot ? "Draw each GET page in both apps with a headless browser and compare the pictures (a few seconds per page, up to 40 pages)." : ps.data?.screenshots ? "Set the old app's URL in Settings first." : "No browser for screenshots on the server (Playwright, Edge or Chrome)."}>
              <input type="checkbox" checked={shots && canShoot} disabled={!canShoot} onChange={(e) => setShots(e.target.checked)} /> Compare screenshots</label>
            <Button onClick={() => go.mutate()} disabled={busy || go.isPending}><Play /> {busy ? "Replaying…" : "Replay"}</Button></>}
        </div>
      </div>
      {(replays.data ?? []).length > 1 && (
        <select value={current ?? ""} onChange={(e) => setPicked(e.target.value)} className="mt-3 h-8 rounded-lg border border-input bg-background px-2 text-[12.5px]">
          {replays.data!.map((r) => <option key={r.id} value={r.id}>{r.started_at ? timeAgo(r.started_at) : ""} · {r.mode === "live" ? "old vs new" : "recorded vs new"} · {r.score != null ? `${r.score}%` : r.status}</option>)}
        </select>)}
      {d ? (
        <div className="mt-3">
          <p className="text-[12.5px]">
            {live(d) ? <>Replaying… {d.progress ? `${d.progress.done} of ${d.progress.total}` : ""}</>
              : d.status === "failed" ? <span className="text-red-600">Replay failed: {d.error}</span>
              : <><Pill tone={(d.score ?? 0) >= d.rules.threshold ? "green" : "red"}>{d.score}%</Pill> {d.equal} of {d.total} requests gave the same answer; {d.green_routes} of {d.routes?.length ?? 0} routes green (at {d.rules.threshold}%). {d.mode === "live" ? `Old ${d.old_url}, new ${d.new_url}.` : `Recorded old responses vs ${d.new_url}.`} {d.started_at ? timeAgo(d.started_at) : ""} by {d.started_by}.</>}</p>
          {(d.routes ?? []).length > 0 && (
            <div className="mt-2 overflow-x-auto"><table className="w-full min-w-[600px] text-[13px]">
              <thead className="border-y border-border text-left text-[11.5px] uppercase tracking-wide text-muted-foreground"><tr><th className="px-3 py-2 font-medium">Route</th><th className="px-3 py-2 font-medium">Parity</th><th className="px-3 py-2 font-medium">Requests</th><th className="px-3 py-2 font-medium">Failing checks</th></tr></thead>
              <tbody>{d.routes!.map((g) => (
                <tr key={g.entry_id} onClick={() => setRoute({ id: g.entry_id, label: g.label ?? g.entry_id })} className="cursor-pointer border-b border-border/60 last:border-0 hover:bg-secondary/40">
                  <td className="px-3 py-2">{g.label}<div className="font-mono text-[11.5px] text-muted-foreground">{g.route}</div></td>
                  <td className="px-3 py-2"><Pill tone={g.green ? "green" : g.score >= 50 ? "amber" : "red"}>{g.score}%</Pill></td>
                  <td className="px-3 py-2 text-[12.5px]">{g.equal} / {g.total}</td>
                  <td className="px-3 py-2 text-[12.5px]">{Object.entries(g.failed_checks).map(([k, v]) => `${CHECK[k] ?? k} ×${v}`).join(", ") || "–"}</td>
                </tr>))}</tbody></table></div>)}
        </div>
      ) : <p className="mt-3 text-[12.5px] text-muted-foreground">No replays yet. Import old-app recordings, set the URLs in Settings, then Replay.</p>}
      {settings && <SettingsDialog plan={plan} onClose={() => setSettings(false)} />}
      {route && current && <RouteResults plan={plan} replay={current} route={route.id} label={route.label} onClose={() => setRoute(null)} />}
    </Card>
  );
}
