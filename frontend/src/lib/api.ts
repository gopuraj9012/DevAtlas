import { API_URL } from "@/config";

/* ------------------------------------------------------------------ client */

const TOKEN_KEY = "devatlas-token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}
export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

type ApiOptions = { method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; body?: unknown; signal?: AbortSignal; headers?: Record<string, string> };

function describe(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : "";
    return `${field ? `${String(field)}: ` : ""}${first.msg ?? "Invalid input"}`;
  }
  return `Request failed (${status})`;
}

export async function api<T>(path: string, opts: ApiOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const isForm = opts.body instanceof FormData;
  if (opts.body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api${path}`, {
      method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
      headers,
      body: opts.body === undefined ? undefined : isForm ? (opts.body as FormData) : JSON.stringify(opts.body),
      signal: opts.signal,
    });
  } catch {
    throw new ApiError(0, "Can't reach the DevAtlas API. Is the backend running?");
  }
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    if (res.status === 401 && token) window.dispatchEvent(new Event("devatlas:unauthorized"));
    throw new ApiError(res.status, describe((data as { detail?: unknown } | null)?.detail, res.status));
  }
  return data as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/** File download that needs the bearer token in a header. */
export async function download(path: string, fallbackName: string) {
  const token = getToken();
  const res = await fetch(`${API_URL}/api${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const data = safeJson(await res.text()) as { detail?: string } | string;
    throw new ApiError(res.status, typeof data === "string" ? data : data?.detail ?? "Download failed");
  }
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const name = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/* ------------------------------------------------------------------ shapes (contracts.md) */

export type System = "legacy" | "modern";
export type Scope = System | "both";
export type Role = "engineer" | "maintainer" | "owner";
export type Origin = "SEED" | "TEAM" | "IMPORTED";

export interface User { id: string; email: string; name: string; role: Role }
export interface AuthResponse { token: string; user: User }

export interface CodeSample { filename: string; lang: string; code: string }

export type Block =
  | { type: "p"; text: string }
  | { type: "h2"; text: string }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "code"; lang: string; filename: string; code: string }
  | { type: "callout"; tone: "info" | "warn" | "danger"; title: string; text: string }
  | { type: "table"; columns: string[]; rows: string[][] }
  | { type: "figure"; caption: string; nodes: string[] }
  | { type: "compare"; title: string; note?: string; legacy: CodeSample; modern: CodeSample }
  | MethodsBlock;

export interface MethodRef { id: string; label: string; confidence: string; line: number; kind?: string }
export interface MethodCard {
  id: string; name: string; kind: string; signature: string; line: number; is_action: boolean; verbs: string[]; route: string | null;
  returns: { kind: string; label: string; view: string | null; targets: string[] }[];
  called_by: MethodRef[]; calls: MethodRef[]; front_end: { kind: string; label: string; view: string; line: number }[];
}
export interface MethodsBlock {
  type: "methods"; project: string | null;
  groups: { type_id: string; type: string; layer: string; file: string; methods: MethodCard[] }[];
}

export interface ArticleSummary {
  id: string; slug: string; doc_id: string; title: string; section: string; system: Scope;
  summary: string; tags: string[]; order: number; project?: string; origin: Origin;
  read_minutes: number; edited_by?: string; updated?: string; created_at?: string;
}
export interface NavLink { slug: string; title: string; doc_id?: string; system?: Scope }
export interface ArticleDetail extends ArticleSummary {
  blocks: Block[]; source_md: string; prev: NavLink | null; next: NavLink | null; sidebar: NavLink[];
}

export interface SystemInfo { key: System; label: string; framework: string; summary: string; projects: number; articles: number }
export interface Overview {
  systems: SystemInfo[];
  start_here: ArticleSummary[];
  counts: { articles: number; terms: number; rules: number; validation: number; steps: number; projects: number };
}

export interface GlossaryEntry {
  id: string; term: string; system: Scope; definition: string;
  legacy_definition?: string | null; modern_definition?: string | null; see_also: string[]; origin: Origin;
}

export interface RuleEntry {
  id: string; rule_id: string; category: "coding" | "validation"; topic?: string; system: Scope;
  title: string; rationale?: string | null; good?: string | null; bad?: string | null; enforced: boolean; origin: Origin;
}

export interface PathStep { id: string; step: number; title: string; detail: string; article: string; system: Scope }
export interface Progress { user_id: string; steps: number[]; articles: string[] }

export interface ChecklistProgress { done: string[]; completed: number; total: number; percent: number }
export interface Project {
  id: string; slug: string; name: string; system: System; framework: string; description: string;
  stack: string[]; repo: string; owner: string; origin: Origin; doc_count: number; checklist: ChecklistProgress;
}
export interface TeamMember {
  id: string; name: string; title: string; role: Role; systems: System[]; owns: string[]; ask_about: string; email: string;
}
export interface ProjectDetail extends Omit<Project, "doc_count" | "checklist"> {
  docs: ArticleSummary[]; owner_profile: TeamMember | null; codebase?: string;
}

export interface ChecklistStep {
  key: string; title: string; detail: string; est: string; verify: string; command: string | null;
  links: { label: string; to: string }[]; docs: { slug: string; title: string }[]; done: boolean;
}
export interface ChecklistPhase { key: string; title: string; steps: ChecklistStep[]; completed: number; total: number }
export interface Checklist {
  project: Pick<Project, "slug" | "name" | "system" | "framework" | "repo" | "stack">;
  phases: ChecklistPhase[]; progress: ChecklistProgress;
}

export type Tier = "shape" | "policy" | "invariant";
export type Severity = "error" | "warn" | "info";
export interface ValidationRule {
  id: string; rule_id: string; name: string; field: string; tier: Tier; system: Scope; constraint: string;
  pattern?: string | null; message?: string | null; severity: Severity; enforced: boolean; projects: string[];
  tags: string[]; notes?: string | null; version?: string; reviewed?: string; legacy_impl?: CodeSample; modern_impl?: CodeSample; origin: Origin;
}

export interface Category { key: string; label: string; count: number }

export interface LearnSnippet {
  id: string; code: string; rule: string; title: string; category: string; system: Scope;
  why_bad: string[]; instead: string; tags: string[]; bad: CodeSample; standard: CodeSample; origin: Origin;
}

export interface Translation {
  id: string; code: string; pattern: string; category: string; intent: string; effort: "S" | "M" | "L";
  risk: "low" | "medium" | "high"; tags: string[]; legacy: CodeSample; modern: CodeSample; steps: string[]; gotchas: string[]; origin: Origin;
}

export interface DeployStep { title: string; detail: string; command?: string; lang?: string; checkpoint?: string; warn?: string }
export interface DeployStage { key: string; label: string; steps: DeployStep[] }
export interface DeploymentFlow {
  id: string; slug: string; name: string; system: System; stack: string; cadence: string; duration: string;
  rollback_window: string; downtime: string; summary: string; stages: DeployStage[];
}
export interface Deployments { stages: { key: string; label: string }[]; flows: DeploymentFlow[] }

export type ContractKind = "table" | "view" | "endpoint" | "soap" | "event" | "file";
export type ContractStatus = "stable" | "draft" | "deprecated";
export type Direction = "legacy_to_modern" | "modern_to_legacy" | "bidirectional";
export interface ContractField { name: string; type: string; required: boolean; notes: string }
export interface DataContract {
  id: string; code: string; name: string; kind: ContractKind; direction: Direction; owner: string; owner_system: Scope;
  status: ContractStatus; version: string; updated: string; summary: string; producers: string[]; consumers: string[];
  fields: ContractField[]; rules: string[]; legacy: CodeSample; modern: CodeSample;
  changes: { version: string; date: string; summary: string; breaking: boolean }[]; origin: Origin;
}
export interface ContractsMeta {
  kinds: Category[]; statuses: { key: ContractStatus; count: number }[];
  directions: { key: Direction; label: string }[]; policy: { title: string; detail: string }[]; total: number;
}
export type Risk = "high" | "medium" | "low";
export interface GraphConsumer { name: string; system: System | "unknown"; slug: string | null }
export interface GraphInterface {
  code: string; name: string; kind: ContractKind; kind_label: string; status: ContractStatus; version: string; owner: string;
  direction: Direction; owner_system: Scope; producers: string[]; legacy_producers: string[]; consumers: GraphConsumer[];
  modern_consumers: number; legacy_consumers: number; unknown_consumers: number; breaking_changes: number; risk: Risk; updated: string;
}
export interface ImpactGraph {
  interfaces: GraphInterface[];
  services: { name: string; system: System | "unknown"; slug: string | null; interfaces: string[] }[];
  edges: { from: string; to: string; system: System | "unknown"; risk: Risk; breaking: boolean }[];
  summary: { interfaces: number; services: number; modern_services: number; unclassified_services: number; edges: number; high_risk: number; breaking_changes: number; sql: number; soap: number };
}

export interface Procedure {
  project_slug: string; name: string; purpose: string; criticality: "critical" | "high" | "medium";
  status: "rewritten" | "partial" | "not-started"; called_by: string[]; tables: string[]; contract: string;
  parameters: { name: string; type: string; direction: string }[]; returns: string; legacy_lang: string; legacy_code: string;
  modern: { service: string; entry: string; flow: string; note: string; lang: string; code: string }; notes: string[];
}
export interface Procedures {
  project: { slug: string; name: string; system: System }; procedures: Procedure[]; note: string;
  summary: { total: number; critical: number; rewritten: number; partial: number; not_started: number; coverage_percent: number };
}

export type SearchType = "article" | "rule" | "validation" | "snippet" | "translation" | "contract" | "deployment" | "term" | "project";
export interface SearchHit { type: SearchType; label: string; hint: string; slug: string; system: Scope | null; excerpt: string; score: number }
export interface SearchResponse { query: string; took_ms: number; count: number; total: number; facets: Category[]; results: SearchHit[] }

export type FeedbackStatus = "open" | "triaged" | "accepted" | "declined";
export interface FeedbackItem {
  id: string; kind: "outdated" | "improvement"; target_type: "standard" | "architecture"; target_ref: string; target_label: string;
  category?: string | null; message: string; severity?: string | null; status: FeedbackStatus; status_note?: string | null;
  vote_count: number; voted: boolean; author_name: string; author_email: string; created_at: string; triaged_by?: string;
}
export interface FeedbackMeta { total: number; statuses: { key: FeedbackStatus; count: number }[]; kinds: { key: string; count: number }[]; target_types: { key: string; count: number }[] }
export interface FeedbackTarget { ref: string; label: string; hint: string }
export interface FeedbackTargets { standards: FeedbackTarget[]; architecture: FeedbackTarget[] }

export interface CoverageRow { total: number; mapped: number; partial: number; not_started: number; percent: number }
export interface CoverageItem {
  name: string; area: "procedures" | "interfaces"; project_slug: string | null; project: string; status: Procedure["status"];
  status_label: string; weight: number; percent: number; contract: string; note: string; link: string;
}
export interface Coverage {
  overall: CoverageRow & { weighted: number }; by_area: (CoverageRow & { key: string; label: string })[];
  items: CoverageItem[]; remaining: CoverageItem[]; note: string;
}

export interface GraphService {
  key: string; name: string; kind: "ui" | "api" | "worker" | "gateway" | "boundary"; kind_label: string; column: number; row: number;
  stack: string; description: string; responsibilities: string[]; external: boolean;
}
export interface GraphEdge {
  from: string; to: string; from_name: string; to_name: string; channel: "endpoint" | "event"; async: boolean;
  labels: string[]; contract: string | null; contract_name: string | null; note: string; external: boolean;
}
export interface ServiceGraph {
  services: GraphService[]; edges: GraphEdge[]; libraries: { name: string; used_by: string[]; note: string }[];
  summary: { services: number; edges: number; sync: number; async: number; external: number; contracts: { code: string; name: string }[] };
  note: string;
}

/* ---- code map ---- */
export type CodeLayer = "Controller" | "Razor page" | "Web Forms page" | "Service" | "BAL" | "DAL" | "Interface" | "Model" | "Validation" | "Infrastructure" | "Other";
export type Confidence = "exact" | "interface" | "likely" | "ambiguous" | "external";
export interface CodeStats {
  files: number; view_files: number; script_files: number; types: number; methods: number; properties: number; actions: number;
  calls_resolved: number; calls_external: number; front_end_links: number; links_unresolved: number; ajax_calls: number; parse_errors: number;
  layers: Partial<Record<CodeLayer, number>>; engine?: "roslyn" | "tree-sitter"; engine_note?: string; di_registrations?: number;
}
export interface DiRegistration { container: string; method: string; service?: string | null; implementation?: string | null; lifetime?: string | null; factory?: boolean; project: string; file: string; line: number; in?: string | null }
export interface ModelProject {
  name: string; path?: string | null; load: "msbuild" | "source-only"; load_note?: string | null; sdk_style: boolean; target_frameworks: string[]; output_kind?: string | null;
  project_sdk?: string | null; project_references: string[]; packages: { name: string; version?: string | null; source: string }[]; documents: number; errors: number; unresolved_type_errors: number;
}
export interface EntryPoint { kind: string; id: string; label: string; file: string; line: number; project: string }
export interface CodeModelInfo { engine?: string; tool?: { name: string; version: string; roslyn?: string }; warnings?: string[]; projects?: ModelProject[]; di?: DiRegistration[]; entry_points?: EntryPoint[] }
export interface CodeTypeSummary {
  id: string; name: string; kind: string; layer: CodeLayer; namespace: string; file: string; controller?: string | null; markup?: string | null;
  methods: number; properties: number; actions: number;
}
export interface CodeViewSummary { path: string; name: string; kind: string }
export interface CodeOverview {
  codebase: string; name: string; stats: CodeStats; generated_at: string; generated_by?: string; types: CodeTypeSummary[]; views: CodeViewSummary[];
  engine?: "roslyn" | "tree-sitter"; model?: CodeModelInfo;
}
export interface CodeCall { label: string; line: number; targets: string[]; confidence: Confidence; via?: string | null; creates?: string }
export interface CodeCaller { id: string; label: string; line: number; confidence: Confidence; kind: string; ui_kind?: string; view?: string }
export interface CodeResult { kind: string; args: (string | null)[]; line: number; view?: string | null; target_label?: string; targets?: string[] }
export interface CodeMember {
  id: string; kind: "method" | "constructor" | "property" | "field" | "event" | "enum_value"; name: string; signature: string; line: number;
  return_type?: string; type?: string; params?: { name: string; type: string }[]; modifiers: string[]; attributes: { name: string; args: string[] }[];
  accessors?: string[]; is_action?: boolean; action_name?: string; http?: { verbs: string[]; routes: string[] };
  calls?: CodeCall[]; results?: CodeResult[]; called_by: CodeCaller[]; ui_callers: CodeCaller[];
}
export interface CodeType {
  id: string; name: string; kind: string; namespace: string; full_name: string; file: string; files: string[]; line: number; layer: CodeLayer;
  bases: string[]; base_types: string[]; implemented_by: string[]; attributes: { name: string; args: string[] }[]; modifiers: string[];
  dependencies: string[]; used_by: string[]; controller?: string | null; area?: string | null; markup?: string | null; members: CodeMember[];
  project?: string | null; registered_as?: { service: string; lifetime?: string | null; container: string; file: string; line: number }[];
  registrations?: { implementation?: string | null; lifetime?: string | null; container: string; factory?: boolean; file: string; line: number }[];
}
export interface CodeLink {
  kind: string; line: number; text?: string; url?: string; action?: string | null; controller?: string | null; area?: string | null;
  page?: string | null; handler?: string | null; method?: string; targets: string[]; view_target?: string;
}
export interface CodeView {
  path: string; name: string; kind: string; model?: string | null; layout?: string | null; layout_resolved?: string | null; layout_source?: string | null;
  partials: { name: string; line: number; resolved?: string | null }[]; components: { name: string; line: number }[]; links: CodeLink[];
  events: { control: string; control_type: string; event: string; handler: string; line: number; targets?: string[] }[];
  controls: { src: string; line: number; resolved?: string | null }[]; code_behind_type?: string; route?: string | null;
  rendered_by: { id: string; label: string; kind: string }[]; used_as_layout_by: string[]; used_as_partial_by: { path: string; line: number }[];
  asp?: ClassicAsp;
}
export interface ClassicAsp {
  language: string; lines: number; site: string; posts: boolean; windows_auth_any: boolean; on_error_resume_next: number;
  functions: { name: string; kind: string; params: string[]; line: number; end_line: number; calls?: string[] }[];
  classes: { name: string; line: number }[]; com: { progid: string; var?: string | null; line: number }[];
  data: { kind: "read" | "write" | "proc"; target: string; via: string; line: number }[];
  session: { scope: string; key: string; access: "read" | "write"; line: number }[]; request: { source: string; name: string; line: number }[];
  guards: string[]; guarded_by: { key: string; in: string }[]; dynamic: { call: string; line: number }[]; sql_injection: { line: number; text: string }[];
  all_includes: string[]; uses_functions: string[];
}
export interface CodeSearchHit { type: string | null; member: string | null; view?: string; label: string; layer: string }

export type SignupMode = "open" | "domain" | "invite";
export type ImportSource = "folder" | "archive" | "github" | "bitbucket" | "git";
export interface LocalConfig { enabled: boolean; roots: string[]; roslyn: boolean }
export interface AuthConfig { signup_mode: SignupMode; allowed_domains: string[]; import_sources: ImportSource[]; public_analysis: boolean; ai: boolean; ai_provider: AiProviderId; ai_user_keys: boolean; ai_providers: AiProvider[] }
export type AiProviderId = "anthropic" | "gemini" | "ollama";
export interface AiProvider { id: AiProviderId; label: string; model: string; user_key: boolean }

export interface AskRef { kind: "method" | "property" | "view" | "doc"; id: string; type?: string; label: string; file: string | null; line: number | null; layer: string }
export interface AskResponse {
  answer: string; chain: { node: string; step: string }[]; related: string[]; confidence: "high" | "medium" | "low";
  follow_ups: string[]; refs: Record<string, AskRef>; ai: boolean; model: string | null; provider: AiProviderId | null; own_key: boolean; project: string; codebase: string;
}

export interface AnalysisResult {
  name: string; engine?: "roslyn" | "tree-sitter"; engine_note?: string | null;
  stats: IngestResult["stats"]; findings: IngestFinding[]; truncated: boolean;
  projects: { slug: string; name: string; system: System; framework: string; stack: string[]; packages: string[] }[];
  docs_preview: { title: string; section: string }[];
  code: {
    stats: CodeStats;
    classes: { id: string; name: string; kind: string; layer: string; namespace: string; file: string; bases: string[]; dependencies: string[]; used_by: string[]; methods: number; properties: { name: string; type: string }[] }[];
    methods_block: MethodsBlock;
    views: { path: string; kind: string; layout: string | null; rendered_by: string[]; links: { kind: string; what: string; targets: string[]; line: number }[]; events: { control: string; event: string; handler: string }[] }[];
    entry_summary?: EntrySummary | null; entries?: EntryPointItem[]; db_summary?: DbSummary | null; db_objects?: DbObject[];
    migration?: { projects: MigrationProject[]; summary: MigrationSummary | null } | null;
    deps?: DependencyGraphData | null;
  };
}
export interface EntryAuth { status: string; roles: string[]; policies: string[]; schemes?: string[]; source: string; detail: string }
export interface EntryPointItem {
  id?: string; kind: string; group: string; label: string; verbs: string[]; routes: string[]; handler?: string | null; type?: string | null; view?: string | null;
  file?: string | null; line?: number | null; project?: string | null; auth?: EntryAuth | null; csrf?: boolean | null; trigger?: string; schedule?: string; notes?: string[];
}
export interface EntrySummary {
  total: number; groups: Record<string, number>; kinds: Record<string, number>; auth: Record<string, number>; open_network: number; unprotected_posts: number;
  globals: (EntryAuth & { scope: string })[]; notes: string[]; truncated: boolean;
}
export interface DbUsage { member: string | null; type: string | null; view?: string | null; label: string; layer?: string | null; kind: "read" | "write" | "exec"; via?: string | null; file: string; line?: number | null; project?: string | null }
export interface DbObject {
  key?: string; kind: string; schema: string; name: string; database?: string | null; file?: string | null; line?: number | null; sources: string[]; defined: boolean;
  columns?: { name: string; type: string; nullable?: boolean; pk?: boolean; identity?: boolean }[];
  foreign_keys?: { columns: string[]; table: string; ref_columns: string[] }[];
  parameters?: { name: string; type: string; direction: string; readonly?: boolean }[]; returns?: string | null; on_table?: string;
  reads?: string[]; writes?: string[]; execs?: string[]; used_by?: DbUsage[]; via_procedures?: { name: string; kind: string; access: string }[];
  called_by_procedures?: string[]; entities?: { entity: string; entity_id?: string | null; context: string; set: string }[];
  counts?: { code: number; readers: number; writers: number; procedures: number };
}
export interface DbSummary {
  databases: { name: string; source: string; path?: string | null }[]; tables: number; views: number; procedures: number; functions: number; triggers: number;
  contexts: number; usages: number; procedures_called_from_code: number; procedures_unused: number; called_not_defined: number; tables_written_by_code: number;
}
export interface DbSurfaceResponse {
  codebase: string; name: string; generated_at: string; summary: DbSummary | null; objects: DbObject[];
  contexts: { id: string; name: string; file: string; line?: number; project?: string | null; sets: { name: string; entity: string; entity_id?: string | null; table: string; how: string }[] }[];
}
export interface MigrationFinding {
  id: string; category: string; title: string; severity: "blocker" | "high" | "medium" | "low"; count: number; days: number; todo: string;
  evidence: { file: string; line?: number | null; text: string }[];
}
export interface MigrationBand { id: string; label: string; meaning: string }
export interface MigrationEffort { size: string; label: string; days: number; range: [number, number] }
export interface MigrationProject {
  name: string; path: string; framework: string; framework_family: string; sdk_style: boolean; kind: string; files: number; lines: number;
  score: number; band: MigrationBand; effort: MigrationEffort; blockers: number; findings: MigrationFinding[]; categories: string[];
}
export interface MigrationSummary {
  projects: number; legacy_projects: number; modern_projects: number; score: number; band: MigrationBand; effort: MigrationEffort | null; blockers: number;
  projects_by_band: Record<string, number>; top_categories: [string, number][];
  method: { score: string; bands: { from: number; id: string; label: string; meaning: string }[]; effort: string; effort_bands: { size: string; label: string; max_days: number | null }[]; caveat: string };
}
export interface MigrationReport { codebase: string; name: string; generated_at: string; projects: MigrationProject[]; summary: MigrationSummary | null }
export interface MigrationStatus {
  enabled: boolean; target_frameworks: string[]; ready: boolean; issues: string[];
  tools: { git: string | null | boolean; dotnet_sdks?: string[] | boolean; net10_sdk: boolean; analyzer: boolean };
  workspace?: { path: string; exists: boolean; writable: boolean; configured: boolean }; local_roots?: string[];
}
export interface MigrationPlan {
  id: string; name: string; project: string; codebase: string; target_framework: string; status: "draft" | "active" | "paused" | "done"; notes?: string | null;
  waves: { wave: number; name: string; projects: string[]; days: number; goal: string }[]; strategies: MigrationStrategy[];
  generated_at?: string | null; source_path?: string | null; plan_summary?: { projects: number; to_migrate: number; waves: number; items: number; days: number; truncated: boolean; by_strategy: Record<string, number> } | null;
  baseline: { score: number; band: string; effort: MigrationEffort | null; blockers: number; at: string } | null;
  created_at: string | null; created_by: string; updated_at: string | null; updated_by: string; counts: { items: number; done: number; runs: number; parity: number; recordings?: number };
  recorder?: RecorderRules;
  ai_enabled?: boolean; ai_enabled_by?: string | null; ai_ready?: boolean;
}
export interface RecorderRules { mask_headers: string[]; mask_fields: string[]; mask_patterns: string[] }
export interface RecordingPart { headers: Record<string, string>; content_type: string | null; body: string | null; size: number | null; truncated: boolean }
export interface ParityRecording {
  id: string; rid: string | null; side: "old" | "new"; at: string; method: string; path: string; query: string | null; status: number | null; duration_ms: number | null;
  endpoint: string | null; route_pattern: string | null; route: Record<string, string> | null; error: string | null;
  entry_id: string | null; entry_label: string | null; matched_by: "route_values" | "template" | "learned" | null; file_name: string | null; imported_at: string | null; imported_by: string;
  request?: RecordingPart; response?: RecordingPart; response_size?: number | null; response_type?: string | null;
  sql?: { text: string; type: string; params: string[]; ms: number | null; objects: string[] }[]; sql_objects?: string[];
}
export interface ParityRules { compare_headers: string[]; body_patterns: string[]; ignore_json_paths: string[]; threshold: number; webforms: "auto" | "on" | "off"; visual_tolerance: number }
export interface ParitySettings { old_url: string | null; new_url: string | null; rules: ParityRules; defaults: ParityRules; allowed_hosts: string[]; screenshots: "playwright" | "browser" | null }
export interface ParityRoute { entry_id: string; label: string | null; route: string | null; wave: number | null; total: number; equal: number; score: number; green: boolean; failed_checks: Record<string, number> }
export interface ParityReplay {
  id: string; plan_id: string; status: "queued" | "running" | "succeeded" | "failed"; old_url: string | null; new_url: string; mode: "live" | "recorded";
  include_unsafe: boolean; screenshots?: boolean; requests: number; rules: ParityRules; started_at: string | null; finished_at: string | null; started_by: string; error?: string | null;
  routes?: ParityRoute[]; equal?: number; total?: number; score?: number | null; green_routes?: number; progress?: { done: number; total: number } | null;
}
export interface ParitySide { status?: number | null; content_type?: string | null; size?: number | null; ms?: number | null; error?: string | null; headers?: Record<string, string>; body?: string | null }
export interface ParityResult {
  id: string; replay_id: string | null; recording_id: string | null; route: string; entry_label: string | null; at: string | null;
  request: { method: string; path: string; query: string | null }; old: ParitySide; new: ParitySide; equal: boolean;
  checks: Record<string, boolean | null>; diffs: { check: string; detail: string; diff?: string }[];
  webforms?: boolean; visual?: { changed_pct: number | null; box: number[] | null; size: number[] | null; error: string | null }; screens?: { old?: string; new?: string; diff?: string };
}
export interface GatewayRouteRow {
  entry_id: string; label: string; route: string; wave: number | null; project: string | null; paths: string[]; target: "old" | "new";
  switched_at: string | null; switched_by: string | null; parity: { score: number; green: boolean; total: number } | null;
  history: number[]; request: GatewayRequest | null;
}
export interface GatewayRequest {
  id: string; entry_id: string; label: string | null; target: "new" | "old"; status: "pending" | "approved" | "rejected" | "cancelled"; note: string | null;
  parity: { score: number; green: boolean; total: number } | null; requested_by: string | null; requested_by_id: string | null; requested_at: string | null;
  decided_by: string | null; decided_at: string | null; decision_note: string | null;
}
export interface GatewayView {
  version: number; force_old: boolean; key_hint: string | null; key_created_at: string | null; last_poll: string | null; config_path: string; key_header: string;
  replay: { id: string; at: string | null; score: number | null; threshold: number } | null; on_new: number; routes: GatewayRouteRow[];
  pending: GatewayRequest[]; recent_decisions: GatewayRequest[];
}
export interface RecordingSummary {
  total: number; entry_points: number; covered_both: number; recorded_any: number; unmatched: { old: number; new: number }; sql_events?: number; sql_unlinked?: number;
  entries: { entry_id: string; label: string; route: string; old: number; new: number; statuses: { old: Record<string, number>; new: Record<string, number> }; last_at: string | null;
    sql?: { expected: string[]; old: string[]; new: string[]; only_old: string[]; only_new: string[]; unexpected: string[]; not_seen: string[] } }[];
}
export type RunStep = "sdk_style" | "retarget" | "multitarget" | "code_fixes" | "scaffold" | "razor_pages" | "codebehind" | "classic_asp" | "corewcf" | "rest_api" | "grpc_api" | "remoting" | "reports" | "state_map" | "rewrite" | "recorder" | "adapters" | "characterize" | "gateway" | "build_fix";
export type FixRule = "httpcontext" | "appsettings" | "binaryformatter";
export interface MigrationRun {
  id: string; plan_id: string; status: "queued" | "running" | "succeeded" | "build_failed" | "no_changes" | "failed" | "discarded";
  steps: RunStep[]; rules: FixRule[]; source_path: string; branch: string; projects: string[]; item_ids: string[]; build_requested: boolean; tests_requested: boolean;
  started_at: string | null; finished_at: string | null; started_by: string; error?: string | null; pr_url?: string | null;
  workspace?: { mode: "worktree" | "snapshot"; repo: string; worktree: string; prefix: string; base: string } | null;
  results: { step: RunStep; changed: string[]; notes: string[] }[];
  build: { ok: boolean; errors: string[]; error_count: number; seconds: number; targets: string[]; tests?: { ok: boolean; failed: number | null; passed: number | null } } | null;
  commit: string | null; stat?: string | null; files_changed?: number; diff?: string | null; diff_truncated?: boolean; log?: string | null;
  kind?: "prepare" | "convert"; base_branch?: string | null;
  net10?: {
    net10_projects?: { project: string; new_project: string; shape: string; sdk: string; lines: number; skipped: boolean }[] | null;
    net10_targets?: string[] | null;
    smoke?: { ok: boolean; url: string; status: number | null; title?: string | null; error?: string } | null;
    todos?: { file: string; line: number; text: string }[] | null;
    leftovers?: { file: string; count: number; errors: { line: number; code: string; message: string }[] }[] | null;
    rewrite_stats?: { files: number; files_changed: number; lines: number; rewrites: number; todos: number } | null;
    recorder?: { proxy: string; old_url: string | null; web_projects: string[] } | null;
    characterization?: { projects: string[]; cases: number | null; notes: string[] } | null;
    gateway?: { project: string; notes: string[] } | null;
    adapters?: { changed: string[]; notes: string[] } | null;
    razor_pages?: { pages: RazorPageResult[]; notes: string[] } | null;
    codebehind?: CodeBehindResult | null;
    classic_asp?: ClassicAspResult | null;
    state_map?: StateMapResult | null;
    corewcf?: CoreWcfResult | null;
    rest_api?: ServiceApiResult | null;
    grpc_api?: ServiceApiResult | null;
    remoting?: RemotingResult | null;
    reports?: ReportsResult | null;
  } | null;
}
export interface CoreWcfResult {
  services: { project: string; new_project: string; services: string[]; build_ok: boolean; flags: string[]; notes: string[]; metadata: boolean;
    endpoints: { service: string; address: string; binding: string; contract: string; supported: boolean; reason: string | null; port: number | null }[];
    errors: { file: string; line: number; code: string; message: string }[] }[];
  notes: string[];
}
export interface ServiceApiResult {
  projects: { project: string; services: string[]; operations: number; left_out: string[]; build_ok: boolean; routes: string[]; rpcs: string[];
    errors: { file: string; line: number; code: string; message: string }[] }[];
  notes: string[];
}
export interface RemotingResult {
  projects: { project: string; skeleton: string | null; build_ok: boolean | null; errors: { file: string; line: number; code: string; message: string }[];
    components: { type: string; tech: "Remoting" | "COM+"; methods: number; callers: number; hosting: string[]; complus: string[]; left_out: string[] }[] }[];
  notes: string[];
}
export interface ReportsResult {
  reports: { file: string; kind: "RDLC" | "RDL" | "Crystal"; target: string; target_label: string; why: string; size: "S" | "M" | "L";
    datasets: string[]; used_by: string[]; unused: boolean; error: string | null }[];
  notes: string[];
}
export interface StateMapRow {
  app: string; scope: "ViewState" | "Session" | "Application" | "Cache" | "TempData"; key: string; target: string; review: boolean; why: string;
  kinds: string[]; reads: string[]; writes: string[]; removes: string[]; at_start: boolean; pages: string[];
}
export interface StateMapResult { rows: StateMapRow[]; counts: Record<string, number>; review: number; notes: string[] }
export interface ClassicAspResult {
  sites: { site: string; project: string; build_ok: boolean; todos: number; com: string[]; pages: { page: string; route: string; razor: string; todos: number; stubs: string[]; ai: string[] }[];
    errors: { file: string; line: number; code: string; message: string }[] }[];
  ai_usage: { calls?: number; model?: string }; notes: string[]; ai?: boolean;
}
export interface CodeBehindResult {
  projects: { project: string; build_ok: boolean; methods: { page: string; method: string; how: string }[]; errors: { file: string; line: number; code: string; message: string }[] }[];
  translated: number; stubbed: number; ai: number; ai_usage: { calls?: number; model?: string; input_tokens?: number; output_tokens?: number }; notes: string[]; ai_used?: boolean;
}
export interface RazorPageResult {
  project: string; page: string; razor: string; route: string; handlers: string[]; properties: number; todos: number;
}
export interface MigrationStrategy {
  project: string; path: string; kind: string; framework: string; score: number | null; effort_days: number; strategy: "in_place" | "strangler" | "rebuild" | "done";
  recipe: string; label: string; target: string; automated: string; reasons: string[]; prerequisites: string[]; confidence: string; wave: number | null;
  override?: string | null; override_note?: string | null;
}
export interface MigrationItem {
  id: string; plan_id: string; title: string; kind: "entry_point" | "project_prep" | "project_convert" | "manual" | "build_fix"; project?: string | null; entry_id?: string | null;
  wave: number; strategy: "in_place" | "strangler" | "rebuild" | "undecided"; estimate_days?: number | null; actual_days?: number | null; owner?: string | null;
  status: "todo" | "in_progress" | "in_review" | "done" | "blocked" | "wont_do"; pr_url?: string | null; notes?: string | null; created_at: string | null; updated_at: string | null;
  issue_url?: string | null; source?: "generated" | "manual" | "build"; recipe?: string | null;
  detail?: { entry_kind?: string; route?: string; verbs?: string[]; auth?: string | null; auth_source?: string | null; handler?: string | null; view?: string | null;
    file?: string | null; line?: number | null; touches?: string[]; prerequisites?: string[]; reasons?: string[]; target?: string; entry_points?: number;
    errors?: { line: number; code: string; message: string }[]; codes?: string[]; run_id?: string; branch?: string };
}
export interface MigrationPortfolio {
  codebases: { codebase: string; name: string | null; project: string | null; mapped_at: string | null; engine: string; scored: boolean; score: number | null; band: MigrationBand | null;
    effort: MigrationEffort | null; blockers: number | null; projects: number | null; legacy_projects: number | null; kinds: string[]; plan: { id: string; name: string; status: string } | null }[];
  summary: { codebases: number; scored: number; with_plan: number; legacy_projects: number; blockers: number; effort_days: [number, number] };
}
export interface DepNode {
  id: string; name: string; kind?: string | null; framework?: string | null; family?: string | null; score?: number | null; band?: string | null;
  effort?: MigrationEffort | null; lines?: number | null; solutions: string[]; layer: number; depends_on: string[]; used_by: string[];
  dependents_total: number; in_cycle: boolean; shared: boolean; blocked_by: string[];
}
export interface DepEdge { from: string; to: string; type: "project" | "assembly"; evidence: string; cross_framework: boolean; in_cycle: boolean }
export interface DependencyGraphData {
  nodes: DepNode[]; edges: DepEdge[]; order: { layer: number; projects: string[] }[];
  summary: { projects: number; references: number; layers: number; cycles: { projects: string[] }[]; shared_libraries: number; dll_references: number;
    cross_framework: number; apps: number; isolated: number; most_depended_on: { id: string; name: string; dependents: number }[] } | null;
}
export interface EntryInventory { codebase: string; name: string; engine: string; generated_at: string; summary: EntrySummary | null; entries: EntryPointItem[] }
export interface AnalysisEnvelope {
  analysis_id: string; expires_in: number; saved: false; can_save: boolean; target: string | null;
  source: IngestResult["source"] | { kind: string; name?: string } | null; result: AnalysisResult;
}
export interface AppSettings extends Omit<AuthConfig, "ai" | "ai_user_keys" | "ai_providers"> { ai_enabled: boolean; ai_model: string; ollama_url: string; allow_user_keys: boolean; migration_assistant: boolean; session_days: number; updated_at: string | null; updated_by: string | null }
export interface AdminUser extends User { active: boolean; origin: Origin; created_at: string | null; last_login_at: string | null }
export interface Invite {
  id: string; code: string; email: string | null; role: Role; created_at: string; expires_at: string; created_by: string;
  used_at: string | null; used_by?: string; revoked_at: string | null; status: "pending" | "used" | "revoked" | "expired";
}
export interface AuditEntry {
  id: string; at: string; action: string; target: string; detail: Record<string, unknown>;
  actor_id: string | null; actor_name: string; actor_email: string | null;
}
export interface AdminSummary { users: number; active: number; by_role: Record<Role, number>; pending_invites: number }

export interface IngestFinding { key: string; label: string; count: number; examples: string[]; risk: boolean }
export interface IngestResult {
  stats: { files: number; source_files: number; lines: number; projects: number; solutions: string[]; by_extension: Record<string, number> };
  findings: IngestFinding[];
  projects: { slug: string; name: string; system: System; framework: string; stack: string[]; created: boolean }[];
  articles: { slug: string; title: string; doc_id: string; section: string; project: string; created: boolean }[];
  truncated: boolean;
  code?: CodeStats & { codebase: string };
  source?: {
    kind: "github" | "bitbucket" | "git" | "archive"; repo?: string; host?: string; name?: string; ref?: string | null; path?: string | null;
    url?: string; files_read: number; files_skipped: number; truncated: boolean; authenticated?: boolean;
  };
}
