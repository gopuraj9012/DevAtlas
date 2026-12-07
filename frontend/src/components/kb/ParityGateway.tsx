import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, KeyRound, Play, Route, Send, Undo2, X } from "lucide-react";
import { api, type GatewayRequest, type GatewayRouteRow, type GatewayView, type MigrationPlan } from "@/lib/api";
import { API_URL } from "@/config";
import { useAuth } from "@/lib/auth";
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

function Trend({ scores }: { scores: number[] }) {
  if (scores.length < 2) return null;
  const w = 56, h = 16, max = 100, min = Math.min(50, ...scores);
  const pts = scores.map((s, i) => `${(i * w) / (scores.length - 1)},${h - ((s - min) / (max - min || 1)) * h}`).join(" ");
  return (
    <svg width={w} height={h} className="ml-2 inline-block align-middle text-muted-foreground" aria-label={`Parity over the last ${scores.length} replays: ${scores.join(", ")}%`}>
      <title>{scores.map((s) => `${s}%`).join(" → ")}</title>
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
}

type Act = { kind: "request" | "back"; row: GatewayRouteRow } | { kind: "approve" | "reject"; req: GatewayRequest };

function Wave({ wave, rows, canEdit, isOwner, me, busy, onAct }: { wave: number | null; rows: GatewayRouteRow[]; canEdit: boolean; isOwner: boolean; me: string | undefined; busy: boolean; onAct: (a: Act) => void }) {
  const measured = rows.filter((r) => r.parity);
  const green = rows.filter((r) => r.parity?.green).length;
  const onNew = rows.filter((r) => r.target === "new").length;
  const avg = measured.length ? Math.round((10 * measured.reduce((s, r) => s + (r.parity?.score ?? 0), 0)) / measured.length) / 10 : null;
  return (
    <div className="mt-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border pb-1.5 text-[12.5px]">
        <span className="font-semibold">{wave != null ? `Wave ${wave}` : "No wave"}</span>
        <span className="text-muted-foreground">{rows.length} entry point(s) · {measured.length} replayed · {green} green · {onNew} on the new app{avg != null ? ` · average parity ${avg}%` : ""}</span>
        <span className="ml-auto flex h-2 w-40 overflow-hidden rounded-full bg-secondary" title={`${onNew} on the new app, ${green - onNew > 0 ? green - onNew : 0} green on the old app, ${rows.length - Math.max(green, onNew)} not ready`}>
          <span className="bg-violet-500" style={{ width: `${(100 * onNew) / rows.length}%` }} />
          <span className="bg-emerald-500" style={{ width: `${(100 * Math.max(0, green - onNew)) / rows.length}%` }} />
        </span>
      </div>
      <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-[13px]"><tbody>{rows.map((r) => {
        const req = r.request;
        return (
          <tr key={r.entry_id} className="border-b border-border/60 last:border-0">
            <td className="w-[36%] px-3 py-2">{r.label}<div className="font-mono text-[11.5px] text-muted-foreground">{r.paths.length ? r.paths.slice(0, 3).join("  ") : "no path the gateway can match yet"}</div></td>
            <td className="whitespace-nowrap px-3 py-2">{r.parity ? <Pill tone={r.parity.green ? "green" : r.parity.score >= 50 ? "amber" : "red"}>{r.parity.score}%</Pill> : <span className="text-[12px] text-muted-foreground">not replayed</span>}<Trend scores={r.history} /></td>
            <td className="px-3 py-2"><Pill tone={r.target === "new" ? "violet" : "neutral"}>{r.target === "new" ? "new app" : "old app"}</Pill>
              {r.switched_at && <div className="text-[11.5px] text-muted-foreground">{timeAgo(r.switched_at)} by {r.switched_by}</div>}
              {req && <div className="text-[11.5px] text-amber-700">Requested by {req.requested_by} {req.requested_at ? timeAgo(req.requested_at) : ""}{req.note ? `: “${req.note}”` : ""}</div>}</td>
            <td className="px-3 py-2 text-right"><div className="flex flex-wrap justify-end gap-1.5">
              {r.target === "new" && canEdit && <Button variant="secondary" disabled={busy} onClick={() => onAct({ kind: "back", row: r })}><Undo2 /> Back to old</Button>}
              {r.target === "old" && !req && canEdit && <Button variant="secondary" disabled={busy || !r.parity?.green || !r.paths.length}
                title={!r.parity?.green ? "Only green routes can move to the new app" : !r.paths.length ? "The gateway has no path for this entry point yet" : "An owner approves the switch"} onClick={() => onAct({ kind: "request", row: r })}><Send /> Request switch</Button>}
              {req && isOwner && req.requested_by_id !== me && <Button disabled={busy} onClick={() => onAct({ kind: "approve", req })}><Check /> Approve</Button>}
              {req && (isOwner || req.requested_by_id === me) && <Button variant="secondary" disabled={busy} onClick={() => onAct({ kind: "reject", req })}><X /> {req.requested_by_id === me ? "Withdraw" : "Reject"}</Button>}
              {req && isOwner && req.requested_by_id === me && <span className="self-center text-[11.5px] text-muted-foreground">another owner approves</span>}
            </div></td>
          </tr>);
      })}</tbody></table></div>
    </div>
  );
}

function NoteDialog({ act, onClose, onGo, busy }: { act: Act; onClose: () => void; onGo: (note: string) => void; busy: boolean }) {
  const [note, setNote] = useState("");
  const label = "row" in act ? act.row.label : act.req.label ?? "";
  const title = { request: "Request the switch to the new app", back: "Send this route back to the old app", approve: "Approve the switch to the new app", reject: "Turn the request down" }[act.kind];
  const text = {
    request: "An owner other than you approves it. The route moves at the gateway's next poll after approval, if it is still green then.",
    back: "The route goes back to the old app at the gateway's next poll. This needs no approval.",
    approve: "The route moves to the new app at the gateway's next poll. Your approval is recorded in the audit log.",
    reject: "The route stays on the old app.",
  }[act.kind];
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={title} description={label} className="w-[min(94vw,560px)]">
        <div className="space-y-3 text-[13px]">
          <p>{text}</p>
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note for the audit log (optional)" maxLength={500}
            className="w-full rounded-lg border border-input bg-background px-2 py-1.5 text-[13px]" />
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => onGo(note)} disabled={busy}>{act.kind === "reject" ? "Turn down" : "Confirm"}</Button></div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ParityGateway({ plan, canEdit }: { plan: MigrationPlan; canEdit: boolean }) {
  const qc = useQueryClient();
  const { user, isOwner } = useAuth();
  const q = useQuery({ queryKey: ["migration", "gateway", plan.id], queryFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway`) });
  const [keyOpen, setKeyOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [act, setAct] = useState<Act | null>(null);
  const done = (v: GatewayView) => qc.setQueryData(["migration", "gateway", plan.id], v);
  const err = (e: unknown) => toast.error(e instanceof Error ? e.message : "That did not work");
  const go = useMutation({
    mutationFn: ({ a, note }: { a: Act; note: string }) => {
      const n = note.trim() || undefined;
      if (a.kind === "request") return api<GatewayView>(`/migration/plans/${plan.id}/gateway/requests`, { body: { entry_id: a.row.entry_id, note: n } });
      if (a.kind === "back") return api<GatewayView>(`/migration/plans/${plan.id}/gateway/switch`, { body: { entry_id: a.row.entry_id, target: "old", note: n } });
      if ("req" in a) return api<GatewayView>(`/migration/gateway/requests/${a.req.id}/${a.kind}`, { body: { note: n } });
      throw new Error("Unknown action");
    },
    onSuccess: (v, { a }) => {
      done(v); setAct(null);
      toast.success({ request: "Switch requested; an owner approves it", back: "Back to the old app at the gateway's next poll", approve: "Approved: the new app takes this route at the next poll", reject: "Request turned down" }[a.kind]);
    },
    onError: err,
  });
  const rollback = useMutation({ mutationFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway/rollback`, { method: "POST" }),
    onSuccess: (v) => { done(v); setConfirm(false); toast.success("Everything goes to the old app at the gateway's next poll"); }, onError: err });
  const resume = useMutation({ mutationFn: () => api<GatewayView>(`/migration/plans/${plan.id}/gateway/resume`, { method: "POST" }), onSuccess: done, onError: err });
  const g = q.data;
  const waves = new Map<number | null, GatewayRouteRow[]>();
  for (const r of g?.routes ?? []) waves.set(r.wave, [...(waves.get(r.wave) ?? []), r]);
  const busy = go.isPending || rollback.isPending || resume.isPending;
  const total = g?.routes.length ?? 0;
  const green = g?.routes.filter((r) => r.parity?.green).length ?? 0;
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div><h2 className="flex items-center gap-1.5 font-semibold"><Route className="h-4 w-4" /> Parity dashboard and gateway</h2>
          <p className="max-w-[780px] text-[12.5px] text-muted-foreground">Parity per wave and entry point from the latest replays, and where the gateway sends each one. Moving a route to the new app takes two people: a maintainer requests it while the route is green, and an owner other than the requester approves it. Sending a route back, or rolling everything back, takes one. Every change is in the audit log.</p></div>
        {canEdit && g && <div className="ml-auto flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => setKeyOpen(true)}><KeyRound /> {g.key_hint ? "New key" : "Create key"}</Button>
          {g.force_old ? <Button onClick={() => resume.mutate()} disabled={busy}><Play /> Resume</Button>
            : <Button variant="secondary" className="text-red-700" onClick={() => setConfirm(true)} disabled={busy}><Undo2 /> Roll back all</Button>}
        </div>}
      </div>
      {g && <>
        <div className="mt-3 grid gap-2 sm:grid-cols-4">
          {[["Entry points", String(total)], ["Green", `${green} of ${total}`], ["On the new app", g.force_old ? "0 (rolled back)" : `${g.on_new} of ${total}`], ["Waiting for approval", String(g.pending.length)]].map(([k, v]) => (
            <div key={k} className="rounded-lg border border-border px-3 py-2"><div className="text-[11.5px] uppercase tracking-wide text-muted-foreground">{k}</div><div className="text-lg font-semibold">{v}</div></div>))}
        </div>
        <p className="mt-2 text-[12.5px]">
          {g.force_old && <><Pill tone="red">rolled back</Pill>{" "}</>}
          Route table version {g.version}. {g.key_hint ? <>Key …{g.key_hint}{g.key_created_at ? ` (${timeAgo(g.key_created_at)})` : ""}; </> : "No gateway key yet; "}
          {g.last_poll ? `the gateway last read its routes ${timeAgo(g.last_poll)}.` : "no gateway has read its routes yet."}
          {g.replay ? ` Parity from the replay ${g.replay.at ? timeAgo(g.replay.at) : ""} (green at ${g.replay.threshold}%).` : " No replay yet, so no route can switch."}</p>
      </>}
      {[...waves.entries()].sort((a, b) => (a[0] ?? 99) - (b[0] ?? 99)).map(([w, rows]) => (
        <Wave key={String(w)} wave={w} rows={rows} canEdit={canEdit && !g?.force_old} isOwner={isOwner && !g?.force_old} me={user?.id} busy={busy} onAct={setAct} />))}
      {g && !g.routes.length && <p className="mt-3 text-[12.5px] text-muted-foreground">No entry points in this plan.</p>}
      {g && g.recent_decisions.length > 0 && (
        <details className="mt-3 text-[12.5px]"><summary className="cursor-pointer text-muted-foreground">Recent decisions</summary>
          <ul className="mt-1 space-y-0.5">{g.recent_decisions.map((d) => (
            <li key={d.id}>{d.label}: <Pill tone={d.status === "approved" ? "green" : "neutral"}>{d.status}</Pill> requested by {d.requested_by}, {d.status === "cancelled" ? "closed" : d.status} by {d.decided_by} {d.decided_at ? timeAgo(d.decided_at) : ""}{d.decision_note ? `: “${d.decision_note}”` : ""}</li>))}</ul>
        </details>)}
      {keyOpen && <KeyDialog plan={plan} onClose={() => setKeyOpen(false)} />}
      {act && <NoteDialog act={act} busy={go.isPending} onClose={() => setAct(null)} onGo={(note) => go.mutate({ a: act, note })} />}
      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent title="Roll back every route?" description="All entry points go back to the old app at the gateway's next poll. Routes stay on the old app until you resume and they are switched again.">
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirm(false)}>Cancel</Button><Button onClick={() => rollback.mutate()} disabled={rollback.isPending}><Undo2 /> Roll back</Button></div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
