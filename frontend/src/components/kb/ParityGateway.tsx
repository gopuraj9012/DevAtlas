import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { KeyRound, Route, Undo2, Play } from "lucide-react";
import { api, type GatewayRouteRow, type GatewayView, type MigrationPlan } from "@/lib/api";
import { API_URL } from "@/config";
import { timeAgo } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Pill } from "@/components/kb/Bits";

function KeyDialog({ plan, onClose }: { plan: MigrationPlan; onClose: () => void }) {
  const qc = useQueryClient();
  const make = useMutation({
    mutationFn: () => api<{ key: string; header: string; config_path: string }>(`/migration/plans/${plan.id}/gateway/key`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["migration", "gateway", plan.id] }),
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not create the key"),
  });
  const k = make.data;
  const base = API_URL || window.location.origin;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Gateway key" description="The gateway reads its route table from DevAtlas with this key. A new key replaces the old one at once." className="w-[min(94vw,640px)]">
        {!k ? (
          <div className="space-y-3 text-[13px]">
            <p>Create a key, then give it to the gateway as the environment variable <span className="font-mono">DevAtlas__Gateway__Key</span>. It is shown once and DevAtlas keeps only a hash.</p>
            <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => make.mutate()} disabled={make.isPending}><KeyRound /> Create key</Button></div>
          </div>
        ) : (
          <div className="space-y-3 text-[13px]">
            <p>Copy it now; it will not be shown again.</p>
            <pre className="whitespace-pre-wrap break-all rounded-md bg-secondary/50 p-2 font-mono text-[12px]">{`DevAtlas__Gateway__Key=${k.key}\nDevAtlas__Gateway__ConfigUrl=${base}/api${k.config_path.replace(/^\/api/, "")}`}</pre>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => { navigator.clipboard?.writeText(k.key); toast.success("Key copied"); }}>Copy key</Button>
              <Button onClick={onClose}>Done</Button></div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Wave({ wave, rows, canEdit, busy, onSwitch }: { wave: number | null; rows: GatewayRouteRow[]; canEdit: boolean; busy: boolean; onSwitch: (r: GatewayRouteRow, to: "old" | "new") => void }) {
  const measured = rows.filter((r) => r.parity);
  const green = rows.filter((r) => r.parity?.green).length;
  const onNew = rows.filter((r) => r.target === "new").length;
  const avg = measured.length ? Math.round((10 * measured.reduce((s, r) => s + (r.parity?.score ?? 0), 0)) / measured.length) / 10 : null;
  return (
    <div className="mt-3">
      <div className="flex flex-wrap items-baseline gap-2 border-b border-border pb-1 text-[12.5px]">
        <span className="font-semibold">{wave != null ? `Wave ${wave}` : "No wave"}</span>
        <span className="text-muted-foreground">{rows.length} entry point(s) · {green} green · {onNew} on the new app{avg != null ? ` · average parity ${avg}%` : " · not replayed yet"}</span>
      </div>
      <div className="overflow-x-auto"><table className="w-full min-w-[680px] text-[13px]"><tbody>{rows.map((r) => (
        <tr key={r.entry_id} className="border-b border-border/60 last:border-0">
          <td className="w-[38%] px-3 py-2">{r.label}<div className="font-mono text-[11.5px] text-muted-foreground">{r.paths.length ? r.paths.slice(0, 3).join("  ") : "no path the gateway can match yet"}</div></td>
          <td className="px-3 py-2">{r.parity ? <Pill tone={r.parity.green ? "green" : r.parity.score >= 50 ? "amber" : "red"}>{r.parity.score}%</Pill> : <span className="text-[12px] text-muted-foreground">not replayed</span>}</td>
          <td className="px-3 py-2"><Pill tone={r.target === "new" ? "violet" : "neutral"}>{r.target === "new" ? "new app" : "old app"}</Pill>
            {r.switched_at && <div className="text-[11.5px] text-muted-foreground">{timeAgo(r.switched_at)} by {r.switched_by}</div>}</td>
          <td className="px-3 py-2 text-right">{canEdit && (r.target === "new"
            ? <Button variant="secondary" disabled={busy} onClick={() => onSwitch(r, "old")}><Undo2 /> Back to old</Button>
            : <Button variant="secondary" disabled={busy || !r.parity?.green || !r.paths.length} title={!r.parity?.green ? "Only green routes can move to the new app" : undefined} onClick={() => onSwitch(r, "new")}><Route /> Switch to new</Button>)}</td>
        </tr>))}</tbody></table></div>
    </div>
  );
}

export function ParityGateway({ plan, canEdit }: { plan: MigrationPlan; canEdit: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["migration", "gateway", plan.id], queryFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway`) });
  const [keyOpen, setKeyOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const done = (v: GatewayView) => qc.setQueryData(["migration", "gateway", plan.id], v);
  const err = (e: unknown) => toast.error(e instanceof Error ? e.message : "That did not work");
  const sw = useMutation({ mutationFn: ({ r, to }: { r: GatewayRouteRow; to: "old" | "new" }) => api<GatewayView>(`/migration/plans/${plan.id}/gateway/switch`, { body: { entry_id: r.entry_id, target: to } }),
    onSuccess: (v, { r, to }) => { done(v); toast.success(`${r.label} now goes to the ${to} app`); }, onError: err });
  const rollback = useMutation({ mutationFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway/rollback`, { method: "POST" }),
    onSuccess: (v) => { done(v); setConfirm(false); toast.success("Everything goes to the old app at the gateway's next poll"); }, onError: err });
  const resume = useMutation({ mutationFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway/resume`, { method: "POST" }), onSuccess: done, onError: err });
  const g = q.data;
  const waves = new Map<number | null, GatewayRouteRow[]>();
  for (const r of g?.routes ?? []) waves.set(r.wave, [...(waves.get(r.wave) ?? []), r]);
  const busy = sw.isPending || rollback.isPending || resume.isPending;
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div><h2 className="flex items-center gap-1.5 font-semibold"><Route className="h-4 w-4" /> Gateway</h2>
          <p className="max-w-[760px] text-[12.5px] text-muted-foreground">The YARP gateway from the run step <i>Create the strangler gateway</i> sends each entry point to the old or the new app; everything else stays on the old app. A route can move to the new app only while its latest replay is green. Rollback sends everything back at the gateway's next poll (15 seconds by default).</p></div>
        {canEdit && g && <div className="ml-auto flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => setKeyOpen(true)}><KeyRound /> {g.key_hint ? "New key" : "Create key"}</Button>
          {g.force_old ? <Button onClick={() => resume.mutate()} disabled={busy}><Play /> Resume</Button>
            : <Button variant="secondary" className="text-red-700" onClick={() => setConfirm(true)} disabled={busy}><Undo2 /> Roll back all</Button>}
        </div>}
      </div>
      {g && <p className="mt-2 text-[12.5px]">
        {g.force_old ? <Pill tone="red">rolled back</Pill> : <Pill tone={g.on_new ? "violet" : "neutral"}>{g.on_new} on the new app</Pill>}{" "}
        Route table version {g.version}. {g.key_hint ? <>Key …{g.key_hint}{g.key_created_at ? ` (${timeAgo(g.key_created_at)})` : ""}; </> : "No gateway key yet; "}
        {g.last_poll ? `the gateway last read its routes ${timeAgo(g.last_poll)}.` : "no gateway has read its routes yet."}
        {g.replay ? ` Parity from the replay ${g.replay.at ? timeAgo(g.replay.at) : ""} (green at ${g.replay.threshold}%).` : " No replay yet, so no route can switch."}</p>}
      {[...waves.entries()].sort((a, b) => (a[0] ?? 99) - (b[0] ?? 99)).map(([w, rows]) => (
        <Wave key={String(w)} wave={w} rows={rows} canEdit={canEdit && !g?.force_old} busy={busy} onSwitch={(r, to) => sw.mutate({ r, to })} />))}
      {g && !g.routes.length && <p className="mt-3 text-[12.5px] text-muted-foreground">No entry points in this plan.</p>}
      {keyOpen && <KeyDialog plan={plan} onClose={() => setKeyOpen(false)} />}
      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent title="Roll back every route?" description="All entry points go back to the old app at the gateway's next poll. Routes stay on the old app until you resume and switch them again.">
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirm(false)}>Cancel</Button><Button onClick={() => rollback.mutate()} disabled={rollback.isPending}><Undo2 /> Roll back</Button></div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
