import { useMemo, useState } from "react";
import { AlertTriangle, GitBranch } from "lucide-react";
import type { DependencyGraphData, DepNode } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { MicroLabel, Pill } from "./Bits";

const BAND_STROKE: Record<string, string> = {
  ready: "hsl(var(--success))", moderate: "hsl(var(--warning))", significant: "hsl(var(--legacy))", rewrite: "hsl(var(--destructive))", modern: "hsl(var(--primary))",
};
const COL_W = 196, GAP_X = 72, BOX_W = 176, BOX_H = 50, GAP_Y = 14, PAD = 16, HEAD = 28;
const MAX_DRAWN = 80;

/** Projects in build/migration order: layer 0 (depends on nothing here) on the left, the apps on the right. */
export function DependencyGraph({ g }: { g: DependencyGraphData }) {
  const [focus, setFocus] = useState<string | null>(null);
  const s = g.summary!;
  const layout = useMemo(() => {
    const pos = new Map<string, { x: number; y: number; n: DepNode }>();
    let maxRows = 0;
    for (const o of g.order) {
      o.projects.forEach((id, row) => {
        const n = g.nodes.find((x) => x.id === id)!;
        pos.set(id, { x: PAD + o.layer * (COL_W + GAP_X), y: HEAD + PAD + row * (BOX_H + GAP_Y), n });
      });
      maxRows = Math.max(maxRows, o.projects.length);
    }
    return { pos, width: PAD * 2 + g.order.length * COL_W + (g.order.length - 1) * GAP_X, height: HEAD + PAD * 2 + maxRows * (BOX_H + GAP_Y) };
  }, [g]);
  const near = useMemo(() => {
    if (!focus) return null;
    const n = g.nodes.find((x) => x.id === focus);
    return new Set([focus, ...(n?.depends_on ?? []), ...(n?.used_by ?? [])]);
  }, [focus, g.nodes]);
  const drawn = g.nodes.length <= MAX_DRAWN;
  const label = (n: DepNode) => [n.framework, n.score != null ? `score ${n.score}` : null].filter(Boolean).join(" · ");

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <GitBranch className="h-4 w-4 text-primary" aria-hidden />
        <h2 className="font-semibold">Dependencies and migration order</h2>
        <span className="text-[12.5px] text-muted-foreground">{s.projects} projects, {s.references} references, {s.layers} layers</span>
      </div>
      <p className="mt-1 text-[12.5px] text-muted-foreground">Migrate left to right: each column only depends on columns to its left, so shared libraries move first. Click a project to highlight what it uses and what uses it.</p>
      <div className="mt-3 flex flex-wrap gap-1.5 text-[12px]">
        {s.shared_libraries > 0 && <Pill>{s.shared_libraries} shared librar{s.shared_libraries === 1 ? "y" : "ies"}</Pill>}
        {s.cycles.length > 0 && <Pill tone="red"><AlertTriangle className="mr-1 inline h-3 w-3 align-[-2px]" aria-hidden />{s.cycles.length} cycle{s.cycles.length === 1 ? "" : "s"}: must move together</Pill>}
        {s.dll_references > 0 && <Pill tone="amber">{s.dll_references} reference{s.dll_references === 1 ? "" : "s"} to a built DLL instead of the project</Pill>}
        {s.cross_framework > 0 && <Pill tone="red">{s.cross_framework} .NET 10 project{s.cross_framework === 1 ? "" : "s"} still referencing .NET Framework</Pill>}
        {s.most_depended_on.slice(0, 3).map((m) => <Pill key={m.id} mono>{m.name}: {m.dependents} depend on it</Pill>)}
      </div>
      {drawn ? (
        <div className="mt-4 overflow-x-auto rounded-xl border border-border">
          <svg width={layout.width} height={layout.height} role="img" aria-label="Project dependency graph in migration order" className="block">
            <defs>
              <marker id="dep-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="hsl(var(--muted-foreground))" /></marker>
            </defs>
            {g.order.map((o) => (
              <text key={o.layer} x={PAD + o.layer * (COL_W + GAP_X)} y={PAD + 8} fontSize="11" fontWeight={600} fill="hsl(var(--muted-foreground))">
                {o.layer === 0 ? "LAYER 0 · MOVE FIRST" : `LAYER ${o.layer}`}
              </text>
            ))}
            {g.edges.map((e, i) => {
              const a = layout.pos.get(e.from), b = layout.pos.get(e.to);
              if (!a || !b) return null;
              const x1 = a.x, y1 = a.y + BOX_H / 2, x2 = b.x + BOX_W, y2 = b.y + BOX_H / 2;
              const same = a.x === b.x;
              const d = same ? `M${a.x + BOX_W} ${y1} C${a.x + BOX_W + 40} ${y1} ${b.x + BOX_W + 40} ${y2} ${x2} ${y2}` : `M${x1} ${y1} C${x1 - 36} ${y1} ${x2 + 36} ${y2} ${x2} ${y2}`;
              const dim = near && !(near.has(e.from) && near.has(e.to) && (e.from === focus || e.to === focus));
              const color = e.in_cycle || e.cross_framework ? "hsl(var(--destructive))" : e.type === "assembly" ? "hsl(var(--warning))" : "hsl(var(--muted-foreground))";
              return <path key={i} d={d} fill="none" stroke={color} strokeWidth={dim ? 0.75 : 1.4} strokeOpacity={dim ? 0.2 : 0.85} strokeDasharray={e.type === "assembly" || e.cross_framework ? "5 4" : undefined} markerEnd="url(#dep-arrow)"><title>{`${e.evidence}${e.type === "assembly" ? " (built DLL)" : ""}`}</title></path>;
            })}
            {[...layout.pos.values()].map(({ x, y, n }) => {
              const dim = near && !near.has(n.id);
              return (
                <g key={n.id} onClick={() => setFocus(focus === n.id ? null : n.id)} style={{ cursor: "pointer" }} opacity={dim ? 0.3 : 1}>
                  <title>{`${n.id}\nUses ${n.depends_on.length}, used by ${n.used_by.length}${n.in_cycle ? "\nIn a cycle" : ""}`}</title>
                  <rect x={x} y={y} width={BOX_W} height={BOX_H} rx="8" fill="hsl(var(--card))" stroke={n.in_cycle ? "hsl(var(--destructive))" : BAND_STROKE[n.band ?? ""] ?? "hsl(var(--border))"} strokeWidth={focus === n.id ? 2.5 : 1.5} />
                  <text x={x + 10} y={y + 20} fontSize="12.5" fontWeight={600} fill="hsl(var(--foreground))">{n.name.length > 24 ? n.name.slice(0, 23) + "…" : n.name}</text>
                  <text x={x + 10} y={y + 37} fontSize="11" fill="hsl(var(--muted-foreground))">{(label(n) || n.kind || "").slice(0, 30)}</text>
                  {n.shared && <circle cx={x + BOX_W - 10} cy={y + 10} r="4" fill="hsl(var(--primary))"><title>Shared library</title></circle>}
                </g>
              );
            })}
          </svg>
        </div>
      ) : (
        <p className="mt-3 text-[12.5px] text-muted-foreground">{g.nodes.length} projects is too many to draw; the order below is the plan.</p>
      )}
      <div className="mt-4">
        <MicroLabel className="mb-1.5">Order</MicroLabel>
        <ol className="space-y-1 text-[12.5px]">
          {g.order.map((o) => (
            <li key={o.layer} className="flex flex-wrap gap-x-1.5"><span className="w-16 shrink-0 font-semibold">Layer {o.layer}</span>
              {o.projects.map((id, i) => { const n = g.nodes.find((x) => x.id === id)!; return <span key={id} className={cn("font-mono", n.in_cycle && "text-destructive")}>{n.name}{i < o.projects.length - 1 ? "," : ""}</span>; })}
            </li>
          ))}
        </ol>
      </div>
    </Card>
  );
}
