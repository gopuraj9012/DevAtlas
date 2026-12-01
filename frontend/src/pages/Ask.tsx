import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  ArrowRight, Bot, Box, Braces, FileCode2, FileText, KeyRound, LayoutTemplate, Loader2, Network, PanelTop, RotateCcw, ScanSearch, Send, Sparkles,
  Workflow, type LucideIcon,
} from "lucide-react";
import { api, type AiProviderId, type AskRef, type AskResponse, type AuthConfig, type Project } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn, initials } from "@/lib/utils";
import { AppShell } from "@/components/shell/AppShell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { EmptyPanel, ErrorBanner, PageHeader, Pill } from "@/components/kb/Bits";
import { Inline } from "@/components/kb/BlockRenderer";

type Turn = { id: number; question: string; reply?: AskResponse; error?: unknown };
type OwnKey = { provider: AiProviderId; key: string; model: string; remember: boolean };

const KEY_STORE = "devatlas.ai-key";
const PROVIDER_NAME: Record<AiProviderId, string> = { anthropic: "Claude", gemini: "Gemini", ollama: "Ollama" };
const KEY_HELP: Partial<Record<AiProviderId, { url: string; hint: string }>> = {
  anthropic: { url: "https://platform.claude.com", hint: "Claude Console → API Keys (starts with sk-ant-)" },
  gemini: { url: "https://aistudio.google.com/apikey", hint: "Google AI Studio → Get API key" },
};

/** A person's own key lives only in this browser: sessionStorage by default, localStorage when they ask to remember it. */
function loadOwnKey(): OwnKey | null {
  try {
    const raw = localStorage.getItem(KEY_STORE) ?? sessionStorage.getItem(KEY_STORE);
    return raw ? (JSON.parse(raw) as OwnKey) : null;
  } catch {
    return null;
  }
}
function storeOwnKey(k: OwnKey | null) {
  localStorage.removeItem(KEY_STORE);
  sessionStorage.removeItem(KEY_STORE);
  if (k) (k.remember ? localStorage : sessionStorage).setItem(KEY_STORE, JSON.stringify(k));
}
const mask = (key: string) => (key.length > 10 ? `${key.slice(0, 6)}…${key.slice(-4)}` : "••••");

function KeyPanel({ config, current, onSave, onClose }: { config?: AuthConfig; current: OwnKey | null; onSave: (k: OwnKey | null) => void; onClose: () => void }) {
  const options = (config?.ai_providers ?? []).filter((p) => p.user_key);
  const [provider, setProvider] = useState<AiProviderId>(current?.provider ?? "gemini");
  const [key, setKey] = useState("");
  const [model, setModel] = useState(current?.provider === provider ? current.model : "");
  const [remember, setRemember] = useState(current?.remember ?? false);
  const help = KEY_HELP[provider];
  const def = options.find((p) => p.id === provider)?.model ?? "";
  return (
    <Card className="mb-3 p-4">
      <div className="flex items-center gap-2 text-sm font-semibold"><KeyRound className="h-4 w-4 text-primary" aria-hidden />Use your own AI key</div>
      <p className="mt-1 text-[12.5px] text-muted-foreground">
        The key stays in this browser and is sent only with your questions. DevAtlas never saves it. Usage is billed to your own account with that provider.
      </p>
      <form className="mt-3 grid gap-3 md:grid-cols-[210px_1fr_180px]" onSubmit={(e) => {
        e.preventDefault();
        const k = key.trim() || (current?.provider === provider ? current.key : "");
        if (k) onSave({ provider, key: k, model: model.trim(), remember });
      }}>
        <div>
          <Label htmlFor="own-provider">Provider</Label>
          <Select id="own-provider" value={provider} onChange={(e) => { setProvider(e.target.value as AiProviderId); setModel(""); }}>
            {options.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </Select>
        </div>
        <div>
          <Label htmlFor="own-key">API key</Label>
          <Input id="own-key" type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} className="font-mono"
            placeholder={current?.provider === provider ? `Saved: ${mask(current.key)} (leave blank to keep)` : "Paste your key"} />
          {help && <a href={help.url} target="_blank" rel="noreferrer" className="mt-1 inline-block text-[11.5px] text-primary hover:underline">Get a key: {help.hint}</a>}
        </div>
        <div>
          <Label htmlFor="own-model">Model (optional)</Label>
          <Input id="own-model" value={model} onChange={(e) => setModel(e.target.value)} className="font-mono" placeholder={def} />
        </div>
        <label className="flex items-center gap-2 text-[12.5px] md:col-span-3">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} className="h-4 w-4 accent-[hsl(var(--primary))]" />
          Remember on this browser (otherwise it is forgotten when you close the tab). Don't tick this on a shared computer.
        </label>
        <div className="flex flex-wrap gap-2 md:col-span-3">
          <Button type="submit" disabled={!key.trim() && current?.provider !== provider}>Use this key</Button>
          {current && <Button type="button" variant="secondary" onClick={() => onSave(null)}>Remove my key</Button>}
          <Button type="button" variant="ghost" onClick={onClose}>Close</Button>
        </div>
      </form>
    </Card>
  );
}

const LAYER_ICON: Record<string, LucideIcon> = {
  View: LayoutTemplate, Controller: Network, "Razor page": PanelTop, "Web Forms page": LayoutTemplate, Service: Workflow, BAL: Workflow,
  DAL: Box, Interface: Braces, Model: FileText, Doc: FileText,
};
const STARTERS = [
  "What happens when a user submits the Contact form?",
  "Where do we write to the database, and which tables?",
  "Which controller actions exist and which views do they return?",
  "Which pages make AJAX calls, and what do they hit?",
];

function refLink(project: string, r: AskRef): string {
  if (r.kind === "doc") return `/article/${r.id}`;
  const q = new URLSearchParams({ tab: "code" });
  if (r.kind === "view") q.set("view", r.id);
  else { if (r.type) q.set("type", r.type); q.set("member", r.id); }
  return `/projects/${project}?${q.toString()}`;
}

function RefChip({ nid, r, project }: { nid: string; r?: AskRef; project: string }) {
  if (!r) return <span className="font-mono text-[12px] text-muted-foreground">[{nid}]</span>;
  const Icon = LAYER_ICON[r.layer] ?? FileCode2;
  return (
    <Link to={refLink(project, r)} title={r.file ? `${r.file}${r.line ? `:${r.line}` : ""}` : r.label}
      className="mx-0.5 inline-flex max-w-full translate-y-[-1px] items-center gap-1 rounded-md border border-primary/20 bg-accent px-1.5 py-0.5 align-middle font-mono text-[12px] font-medium text-primary hover:border-primary/50">
      <Icon className="h-3 w-3 shrink-0" aria-hidden /><span className="truncate">{r.label}</span>
    </Link>
  );
}

/** Answer text: paragraphs and "- " lists, `code`, **bold**, and [n3] references as clickable chips. */
function AnswerText({ text, refs, project }: { text: string; refs: Record<string, AskRef>; project: string }) {
  const renderLine = (line: string, key: number): ReactNode => (
    <Fragment key={key}>
      {line.split(/(\[n\d+\](?:\s*,?\s*\[n\d+\])*)/g).map((part, i) => {
        const ids = part.match(/n\d+/g);
        if (ids && /^\[n\d+\]/.test(part)) return <Fragment key={i}>{ids.map((id) => <RefChip key={id} nid={id} r={refs[id]} project={project} />)}</Fragment>;
        return <Inline key={i} text={part} />;
      })}
    </Fragment>
  );
  const blocks = text.split(/\n{2,}/);
  return (
    <div className="space-y-3 text-[15px] leading-relaxed">
      {blocks.map((b, bi) => {
        const lines = b.split("\n").filter((l) => l.trim());
        if (lines.length && lines.every((l) => /^\s*([-*]|\d+\.)\s+/.test(l))) {
          return <ul key={bi} className="list-disc space-y-1 pl-5">{lines.map((l, li) => <li key={li}>{renderLine(l.replace(/^\s*([-*]|\d+\.)\s+/, ""), li)}</li>)}</ul>;
        }
        return <p key={bi}>{lines.map((l, li) => <Fragment key={li}>{li > 0 && <br />}{renderLine(l, li)}</Fragment>)}</p>;
      })}
    </div>
  );
}

function Walkthrough({ reply }: { reply: AskResponse }) {
  if (!reply.chain.length) return null;
  return (
    <div className="mt-5">
      <div className="micro-label mb-2">Walkthrough</div>
      <ol className="relative space-y-2">
        {reply.chain.map((c, i) => {
          const r = reply.refs[c.node];
          const Icon = LAYER_ICON[r?.layer ?? ""] ?? FileCode2;
          return (
            <li key={i} className="relative flex gap-3">
              <div className="flex flex-col items-center">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary font-mono text-[11px] font-bold text-primary-foreground">{i + 1}</span>
                {i < reply.chain.length - 1 && <span className="mt-1 w-px flex-1 bg-primary/25" aria-hidden />}
              </div>
              <Link to={r ? refLink(reply.project, r) : "#"} className="group mb-1 flex-1 rounded-xl border border-border bg-card px-3.5 py-2.5 transition-colors hover:border-primary/40 hover:bg-accent/40">
                <div className="flex flex-wrap items-center gap-2">
                  <Icon className="h-3.5 w-3.5 text-primary" aria-hidden />
                  <span className="font-mono text-[13px] font-semibold">{r?.label ?? c.node}</span>
                  {r && <Pill>{r.layer}</Pill>}
                  {r?.file && <span className="ml-auto truncate font-mono text-[11px] text-muted-foreground">{r.file.split("/").slice(-2).join("/")}{r.line ? `:${r.line}` : ""}</span>}
                </div>
                <p className="mt-1 text-[13.5px] text-foreground/85">{c.step}</p>
              </Link>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function ReplyCard({ turn, onAsk }: { turn: Turn; onAsk: (q: string) => void }) {
  const r = turn.reply!;
  return (
    <Card className="p-5">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-primary-foreground" aria-hidden><Sparkles className="h-3.5 w-3.5" /></span>
        <span className="text-sm font-semibold">DevAtlas</span>
        {r.ai ? <Pill tone={r.confidence === "high" ? "green" : r.confidence === "medium" ? "amber" : "orange"}>{r.confidence} confidence</Pill> : <Pill tone="amber">code map only</Pill>}
        {r.ai && r.provider && <Pill mono>{r.model ?? PROVIDER_NAME[r.provider]}{r.own_key ? " · your key" : ""}</Pill>}
        <span className="ml-auto text-[11px] text-muted-foreground">{Object.keys(r.refs).length} code map nodes read</span>
      </div>
      <AnswerText text={r.answer} refs={r.refs} project={r.project} />
      <Walkthrough reply={r} />
      {r.related.length > 0 && (
        <div className="mt-4">
          <div className="micro-label mb-1.5">Also relevant</div>
          <div className="flex flex-wrap gap-1">{r.related.map((n) => <RefChip key={n} nid={n} r={r.refs[n]} project={r.project} />)}</div>
        </div>
      )}
      {r.follow_ups.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {r.follow_ups.map((f) => (
            <button key={f} type="button" onClick={() => onAsk(f)} className="inline-flex items-center gap-1.5 rounded-full border border-border px-3 py-1.5 text-left text-[12.5px] text-muted-foreground transition-colors hover:border-primary/40 hover:bg-accent hover:text-primary">
              {f} <ArrowRight className="h-3 w-3" aria-hidden />
            </button>
          ))}
        </div>
      )}
    </Card>
  );
}

export default function Ask() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/projects") });
  const config = useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/auth/config"), staleTime: 60_000 });
  const mapped = useMemo(() => (projects.data ?? []).filter((p) => (p as Project & { codebase?: string }).codebase), [projects.data]);
  const slug = params.get("project") ?? mapped[0]?.slug ?? "";
  const project = mapped.find((p) => p.slug === slug);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [ownKey, setOwnKey] = useState<OwnKey | null>(loadOwnKey);
  const [keyOpen, setKeyOpen] = useState(false);
  const keysAllowed = !!config.data?.ai_user_keys;
  const activeKey = keysAllowed ? ownKey : null;
  const saveKey = (k: OwnKey | null) => { storeOwnKey(k); setOwnKey(k); setKeyOpen(false); };
  const [text, setText] = useState("");
  const counter = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => { setTurns([]); }, [slug]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [turns]);

  const ask = useMutation({
    mutationFn: ({ question, history }: { id: number; question: string; history: { role: string; content: string }[] }) =>
      api<AskResponse>(`/projects/${slug}/ask`, {
        body: { question, history },
        headers: activeKey ? { "X-AI-Provider": activeKey.provider, "X-AI-Key": activeKey.key, ...(activeKey.model ? { "X-AI-Model": activeKey.model } : {}) } : undefined,
      }),
    onSuccess: (reply, v) => setTurns((ts) => ts.map((t) => (t.id === v.id ? { ...t, reply } : t))),
    onError: (error, v) => setTurns((ts) => ts.map((t) => (t.id === v.id ? { ...t, error } : t))),
  });

  function send(q: string) {
    const question = q.trim();
    if (!question || ask.isPending || !slug) return;
    const history = turns.filter((t) => t.reply).slice(-3).flatMap((t) => [{ role: "user", content: t.question }, { role: "assistant", content: t.reply!.answer }]);
    const id = ++counter.current;
    setTurns((ts) => [...ts, { id, question }]);
    setText("");
    ask.mutate({ id, question, history });
  }
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); }
  };

  return (
    <AppShell>
      <PageHeader
        eyebrow="Ask the codebase"
        title="Ask how the code works"
        description="Ask in plain words. DevAtlas finds the views, actions, services, repositories and tables involved in its code map, then explains the path with links to the exact files and lines."
        actions={mapped.length > 0 && (
          <Select aria-label="Codebase" value={slug} onChange={(e) => setParams({ project: e.target.value })} className="h-9 w-[240px]">
            {mapped.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
          </Select>
        )}
      />
      {projects.isError && <ErrorBanner error={projects.error} onRetry={() => projects.refetch()} />}
      {projects.data && mapped.length === 0 ? (
        <EmptyPanel icon={ScanSearch} title="No code map to ask yet" text="Analyse a codebase and save it to the knowledge base first; the chat answers from its code map."
          action={<Link to="/ingest"><Button>Analyse a codebase</Button></Link>} />
      ) : (
        <div className="mx-auto max-w-[900px]">
          {config.data && !config.data.ai && !activeKey && (
            <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-warning/30 bg-warning/5 px-4 py-3 text-[13px]">
              <span className="min-w-0 flex-1">
                AI answers aren't set up on the server ({user?.role === "owner" ? "add a key in backend/.env or pick a provider in Admin → Settings" : "an owner can set them up"}).
                You still get the matching chain from the code map{keysAllowed ? ", or you can use your own Claude or Gemini key" : ""}.
              </span>
              {keysAllowed && !keyOpen && <Button size="sm" variant="secondary" onClick={() => setKeyOpen(true)}><KeyRound /> Use my own key</Button>}
            </div>
          )}
          {keyOpen && keysAllowed && <KeyPanel config={config.data} current={ownKey} onSave={saveKey} onClose={() => setKeyOpen(false)} />}
          {turns.length === 0 && (
            <Card className="p-6">
              <div className="flex items-center gap-2 text-sm font-semibold"><Bot className="h-4 w-4 text-primary" aria-hidden />Try asking about {project?.name ?? "this codebase"}</div>
              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                {STARTERS.map((s) => (
                  <button key={s} type="button" onClick={() => send(s)} className="rounded-xl border border-border px-3.5 py-3 text-left text-[13.5px] transition-colors hover:border-primary/40 hover:bg-accent/50">{s}</button>
                ))}
              </div>
              <p className="mt-4 text-[12px] text-muted-foreground">Answers come only from this codebase's code map and docs. Only names, signatures, file paths, line numbers and table names are sent to the AI, never source code.</p>
            </Card>
          )}
          <div className="space-y-4">
            {turns.map((t) => (
              <div key={t.id} className="space-y-3">
                <div className="flex justify-end gap-2.5">
                  <div className="max-w-[80%] rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-[14.5px] text-primary-foreground">{t.question}</div>
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent text-[11px] font-bold text-primary" aria-hidden>{initials(user?.name ?? "?")}</span>
                </div>
                {t.reply ? <ReplyCard turn={t} onAsk={send} />
                  : t.error ? <ErrorBanner error={t.error} onRetry={() => { setTurns((ts) => ts.filter((x) => x.id !== t.id)); send(t.question); }} />
                  : (
                    <Card className="flex items-center gap-3 p-5 text-sm text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden />Reading the code map and tracing the path…
                    </Card>
                  )}
              </div>
            ))}
          </div>
          <div ref={bottom} />
          <div className="sticky bottom-9 z-10 mt-6 rounded-2xl border border-border bg-card/95 p-2 shadow-lift backdrop-blur">
            <div className="flex items-end gap-2">
              <textarea value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} rows={1} placeholder={`Ask about ${project?.name ?? "the code"}…`}
                aria-label="Your question" className="max-h-40 min-h-[40px] flex-1 resize-none bg-transparent px-3 py-2 text-[14.5px] outline-none placeholder:text-muted-foreground" />
              {turns.length > 0 && <Button variant="ghost" size="icon" onClick={() => setTurns([])} aria-label="New conversation" title="New conversation"><RotateCcw /></Button>}
              {keysAllowed && (
                <Button variant={activeKey ? "secondary" : "ghost"} size={activeKey ? "default" : "icon"} onClick={() => setKeyOpen(!keyOpen)}
                  aria-label={activeKey ? `Using your ${PROVIDER_NAME[activeKey.provider]} key` : "Use your own AI key"} title={activeKey ? `Using your ${PROVIDER_NAME[activeKey.provider]} key ${mask(activeKey.key)}` : "Use your own AI key"}>
                  <KeyRound />{activeKey && <span className="text-[12px]">{PROVIDER_NAME[activeKey.provider]}</span>}
                </Button>
              )}
              <Button onClick={() => send(text)} disabled={!text.trim() || ask.isPending || !slug} aria-label="Ask"><Send /> Ask</Button>
            </div>
          </div>
          <p className={cn("mt-2 text-center text-[11.5px] text-muted-foreground")}>Enter to send · Shift+Enter for a new line · answers can be wrong, so check the linked code</p>
        </div>
      )}
    </AppShell>
  );
}
