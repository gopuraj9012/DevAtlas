import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  ArrowDownLeft, ArrowUpRight, ChevronDown, ChevronsDownUp, ChevronsUpDown, CornerDownRight, FileCode2, Globe, LayoutTemplate,
  Link2, MousePointerClick, Search, Send, Zap, type LucideIcon,
} from "lucide-react";
import type { MethodCard, MethodsBlock as MethodsBlockT } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Chip, Pill } from "./Bits";

type Filter = "all" | "actions" | "frontend" | "entry" | "unused";

const FE_ICON: Record<string, LucideIcon> = {
  actionlink: Link2, url_action: Link2, tag_helper: Link2, page_link: Link2, href: Link2, form: Send, postback: Send,
  ajax: Zap, fetch: Zap, page_method: Zap, ajax_actionlink: Zap, event: MousePointerClick, lifecycle: Globe, page_handler: Globe, child_action: CornerDownRight,
};
const CONF_TONE: Record<string, "green" | "violet" | "amber" | "orange" | "neutral"> = { exact: "green", interface: "violet", likely: "amber", ambiguous: "orange" };

function codeLink(project: string | null, p: { type?: string; member?: string; view?: string }): string | null {
  if (!project) return null;
  const q = new URLSearchParams({ tab: "code" });
  if (p.view) q.set("view", p.view);
  if (p.type) q.set("type", p.type);
  if (p.member) q.set("member", p.member);
  return `/projects/${project}?${q.toString()}`;
}

function ownerOf(id: string): string {
  return id.split("(")[0].split(".").slice(0, -1).join(".");
}

function RefChip({ to, children, title, tone }: { to: string | null; children: ReactNode; title?: string; tone?: string }) {
  const cls = cn(
    "inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-[12px] leading-tight transition-colors",
    tone === "frontend" ? "border-primary/20 bg-accent/60" : "border-border bg-card",
    to && "hover:border-primary/40 hover:bg-accent",
  );
  return to ? <Link to={to} className={cls} title={title}>{children}</Link> : <span className={cls} title={title}>{children}</span>;
}

function Facet({ icon: Icon, title, count, empty, children, stack }: { icon: LucideIcon; title: string; count: number; empty: string; children: ReactNode; stack?: boolean }) {
  return (
    <div className="min-w-0 rounded-xl bg-secondary/50 p-3">
      <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-muted-foreground">
        <Icon className="h-3.5 w-3.5" aria-hidden />{title}<span className="font-mono normal-case tracking-normal">{count}</span>
      </div>
      {count === 0 ? <p className="text-[12.5px] leading-snug text-muted-foreground">{empty}</p> : <div className={cn("flex gap-1.5", stack ? "flex-col items-start" : "flex-wrap")}>{children}</div>}
    </div>
  );
}

function MethodItem({ m, project, open, onToggle }: { m: MethodCard; project: string | null; open: boolean; onToggle: () => void }) {
  const memberLink = codeLink(project, { type: ownerOf(m.id), member: m.id });
  return (
    <li className={cn("overflow-hidden rounded-xl border bg-card transition-shadow", open ? "border-primary/30 shadow-soft" : "border-border")}>
      <button type="button" onClick={onToggle} aria-expanded={open} className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-secondary/40">
        <span className={cn("mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg", m.is_action ? "bg-accent text-primary" : "bg-secondary text-muted-foreground")} aria-hidden>
          <FileCode2 className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-[14px] font-semibold">{m.name}</span>
            {m.is_action && <Pill tone="violet">action</Pill>}
            {m.verbs.map((v) => <Pill key={v} mono>{v}</Pill>)}
            {m.called_by.length === 0 && m.front_end.length === 0 && m.kind === "method" && <Pill tone="amber">not called</Pill>}
          </div>
          <div className="mt-0.5 truncate font-mono text-[12px] text-muted-foreground" title={m.signature}>{m.signature}</div>
        </div>
        <div className="hidden shrink-0 items-center gap-3 pt-1 text-[11.5px] text-muted-foreground sm:flex" aria-hidden>
          <span className="inline-flex items-center gap-0.5" title="Called by"><ArrowDownLeft className="h-3 w-3" />{m.called_by.length}</span>
          <span className="inline-flex items-center gap-0.5" title="Calls"><ArrowUpRight className="h-3 w-3" />{m.calls.length}</span>
          <span className="inline-flex items-center gap-0.5" title="Front-end callers"><Globe className="h-3 w-3" />{m.front_end.length}</span>
          <span className="font-mono">L{m.line}</span>
        </div>
        <ChevronDown className={cn("mt-1.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="animate-fade-in border-t border-border px-4 pb-4 pt-3">
          {(m.route || memberLink) && (
            <div className="mb-3 flex flex-wrap items-center gap-2 text-[12px]">
              {m.route && <code className="inline-code">{m.verbs.join("|") || "ANY"} {m.route}</code>}
              <span className="text-muted-foreground">line {m.line}</span>
              {memberLink && <Link to={memberLink} className="ml-auto font-medium text-primary hover:underline">Open in code map →</Link>}
            </div>
          )}
          <div className="grid gap-2.5 sm:grid-cols-2">
            <Facet icon={ArrowDownLeft} title="Called by" count={m.called_by.length} empty={m.front_end.length ? "No C# caller. It is reached from the front end." : "Nothing in this codebase calls it."}>
              {m.called_by.map((c, i) => (
                <RefChip key={i} to={codeLink(project, c.kind === "ui" ? {} : { type: ownerOf(c.id), member: c.id })} title={`${c.confidence}, line ${c.line}`}>
                  {c.kind === "redirect" && <CornerDownRight className="h-3 w-3 text-muted-foreground" aria-label="redirect" />}
                  <span className="truncate font-mono">{c.label}</span>
                  {c.confidence !== "exact" && <Pill tone={CONF_TONE[c.confidence] ?? "neutral"} className="h-4 px-1.5 text-[9.5px]">{c.confidence}</Pill>}
                </RefChip>
              ))}
            </Facet>
            <Facet icon={ArrowUpRight} title="Calls" count={m.calls.length} empty="Calls nothing else in this codebase.">
              {m.calls.map((c, i) => (
                <RefChip key={i} to={codeLink(project, { type: ownerOf(c.id), member: c.id })} title={`${c.confidence}, line ${c.line}`}>
                  <span className="truncate font-mono">{c.label}</span>
                  {c.confidence !== "exact" && <Pill tone={CONF_TONE[c.confidence] ?? "neutral"} className="h-4 px-1.5 text-[9.5px]">{c.confidence}</Pill>}
                </RefChip>
              ))}
            </Facet>
            <Facet icon={Globe} title="Front-end callers" count={m.front_end.length} empty="No view, form, script or control reaches it." stack>
              {m.front_end.map((f, i) => {
                const Icon = FE_ICON[f.kind] ?? Globe;
                return (
                  <RefChip key={i} tone="frontend" to={codeLink(project, { view: f.view })} title={f.view}>
                    <Icon className="h-3 w-3 shrink-0 text-primary" aria-hidden />
                    <span className="font-medium">{f.label}</span>
                    <span className="truncate font-mono text-muted-foreground">{f.view.split("/").pop()} · L{f.line}</span>
                  </RefChip>
                );
              })}
            </Facet>
            <Facet icon={LayoutTemplate} title="Returns" count={m.returns.length} empty={m.is_action ? "No view or redirect found." : "Not an action result."}>
              {m.returns.map((r, i) => (
                <RefChip key={i} to={r.view ? codeLink(project, { view: r.view }) : r.targets[0] ? codeLink(project, { type: ownerOf(r.targets[0]), member: r.targets[0] }) : null}>
                  <span className="text-muted-foreground">{r.kind.replace(/_/g, " ")}</span>
                  {r.label && <span className="truncate font-mono font-medium">{r.label}</span>}
                </RefChip>
              ))}
            </Facet>
          </div>
        </div>
      )}
    </li>
  );
}

export function MethodsBlock({ block }: { block: MethodsBlockT }) {
  const total = block.groups.reduce((n, g) => n + g.methods.length, 0);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState<Set<string>>(() => new Set(total <= 10 ? block.groups.flatMap((g) => g.methods.map((m) => m.id)) : []));
  const counts = useMemo(() => {
    const all = block.groups.flatMap((g) => g.methods);
    return {
      actions: all.filter((m) => m.is_action).length,
      frontend: all.filter((m) => m.front_end.length > 0).length,
      entry: all.filter((m) => m.called_by.length === 0 && m.front_end.length > 0).length,
      unused: all.filter((m) => m.kind === "method" && m.called_by.length === 0 && m.front_end.length === 0).length,
    };
  }, [block]);
  const groups = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const keep = (m: MethodCard) =>
      (!needle || m.name.toLowerCase().includes(needle) || m.signature.toLowerCase().includes(needle)) &&
      (filter === "all" || (filter === "actions" && m.is_action) || (filter === "frontend" && m.front_end.length > 0) ||
        (filter === "entry" && m.called_by.length === 0 && m.front_end.length > 0) ||
        (filter === "unused" && m.kind === "method" && m.called_by.length === 0 && m.front_end.length === 0));
    return block.groups
      .map((g) => ({ ...g, methods: g.methods.filter(keep), match: !!needle && g.type.toLowerCase().includes(needle) }))
      .map((g) => (g.match && g.methods.length === 0 ? { ...g, methods: block.groups.find((x) => x.type_id === g.type_id)!.methods } : g))
      .filter((g) => g.methods.length > 0);
  }, [block, q, filter]);
  const shown = groups.reduce((n, g) => n + g.methods.length, 0);
  const allOpen = shown > 0 && groups.every((g) => g.methods.every((m) => open.has(m.id)));
  const toggle = (id: string) => setOpen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <div className="not-prose my-6 space-y-4 text-[14px] leading-normal">
      <div className="rounded-xl border border-border bg-card p-3 shadow-soft">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter methods or classes" aria-label="Filter methods"
              className="h-9 w-full rounded-lg border border-input bg-background pl-9 pr-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring" />
          </div>
          <button type="button" onClick={() => setOpen(allOpen ? new Set() : new Set(groups.flatMap((g) => g.methods.map((m) => m.id))))}
            className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-border px-3 text-[13px] font-medium hover:bg-secondary">
            {allOpen ? <ChevronsDownUp className="h-4 w-4" /> : <ChevronsUpDown className="h-4 w-4" />}{allOpen ? "Collapse all" : "Expand all"}
          </button>
        </div>
        <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label="Show">
          <Chip active={filter === "all"} onClick={() => setFilter("all")} count={total}>All</Chip>
          {counts.actions > 0 && <Chip active={filter === "actions"} onClick={() => setFilter("actions")} count={counts.actions}>Actions</Chip>}
          <Chip active={filter === "frontend"} onClick={() => setFilter("frontend")} count={counts.frontend}>Used by the front end</Chip>
          <Chip active={filter === "entry"} onClick={() => setFilter("entry")} count={counts.entry}>Entry points</Chip>
          <Chip active={filter === "unused"} onClick={() => setFilter("unused")} count={counts.unused}>Not called</Chip>
        </div>
      </div>
      {shown === 0 && <p className="rounded-xl border border-dashed border-border px-4 py-6 text-center text-sm text-muted-foreground">No methods match.</p>}
      {groups.map((g) => (
        <section key={g.type_id}>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            {block.project ? <Link to={codeLink(block.project, { type: g.type_id })!} className="font-mono text-[15px] font-bold hover:text-primary">{g.type}</Link>
              : <span className="font-mono text-[15px] font-bold">{g.type}</span>}
            <Pill tone="violet">{g.layer}</Pill>
            <span className="truncate font-mono text-[12px] text-muted-foreground">{g.file.split("/").pop()}</span>
            <span className="ml-auto text-[12px] text-muted-foreground">{g.methods.length} method{g.methods.length === 1 ? "" : "s"}</span>
          </div>
          <ul className="space-y-2">
            {g.methods.map((m) => <MethodItem key={m.id} m={m} project={block.project} open={open.has(m.id)} onToggle={() => toggle(m.id)} />)}
          </ul>
        </section>
      ))}
    </div>
  );
}
