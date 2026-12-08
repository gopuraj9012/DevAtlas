# API contracts — Eng Handbook

Base: `${API_URL}/api`. Auth: `Authorization: Bearer <jwt>` (HS256, 7-day TTL, `JWT_SECRET`).
All documents expose `id` (never `_id`).

## Auth
- `POST /auth/signup` {email, password, name?} → `{token, user}` | 409 duplicate
- `POST /auth/login` {email, password} → `{token, user}` | 401
- `GET /auth/me` → `user` | 401

`user` = `{id, email, name, role}`

## Content (public read)
- `GET /overview` → `{systems[], start_here[], counts{articles,terms,rules,validation,steps}}`
- `GET /articles?section=&system=` → `ArticleSummary[]` (no blocks)
- `GET /articles/{slug}` → `ArticleDetail` = summary + `blocks[]`, `source_md`, `prev`, `next`, `sidebar[]` | 404
- `GET /glossary?q=` → `GlossaryEntry[]`
- `GET /rules?category=coding|validation` → `RuleEntry[]`
- `GET /path` → `PathStep[]` (ordered by `step`)
- `GET /search?q=` → `{type: article|term|rule, label, hint, slug?}[]`

## Writes (auth required)
- `POST /articles` {title, section, system, summary, tags[], blocks[], source_md} → `ArticleSummary`
- `PUT /articles/{slug}` {title?, summary?, tags?, blocks?, source_md?} → `ArticleSummary`
- `POST /glossary` {term, system, definition, legacy_definition?, modern_definition?, see_also[]} → entry | 409
- `POST /rules` {rule_id?, category, system, title, rationale?, good?, bad?} → rule

## Progress (auth required, per-user isolation)
- `GET /progress` → `{user_id, steps: int[], articles: string[]}`
- `POST /progress/step` {step:int} → toggles, returns progress
- `POST /progress/article` {slug:str} → toggles read state, returns progress

## Collections
`users` · `articles` (blocks + source_md) · `glossary` · `rules` (category coding|validation) · `path` · `progress`

## Block schema (article body)
`p` {text} · `h2` {text} · `ul`/`ol` {items[]} · `code` {lang, filename, code} ·
`callout` {tone: info|warn|danger, title, text} · `table` {columns[], rows[][]} ·
`figure` {caption, nodes[]} · `compare` {title, note?, legacy{filename,lang,code}, modern{...}}

Markdown subset (editing round-trip): `##`, `-`, `1.`, ```` ```lang file ````, `> [tone] Title`,
pipe tables, `:::figure Caption` + `A | B | C`, `:::compare Title` + two code fences.

## Validation library (canonical repository of rules)
`GET /api/validation?q=&system=&tier=&severity=&project=` → `ValidationRule[]`
- `system` filter is inclusive: `?system=legacy` returns rules scoped `legacy` **and** `both`.
- `q` searches `rule_id`, `name`, `field`, `constraint`, `message`, `tags`, `projects`, `tier`, `notes`.
- `GET /api/validation/{rule_id}` → single rule | 404
- `POST /api/validation` (auth) `{name, field, tier?, system?, constraint?, pattern?, message?, severity?, enforced?, projects?, tags?, notes?}`
  - 400 without name/field, 409 on duplicate name; auto `rule_id` = next `VR-0NN`; `origin: "TEAM"`.
  - Invalid `tier`/`severity`/`system` fall back to `shape`/`error`/`both`.

`ValidationRule` = `{id, rule_id, name, field, tier: shape|policy|invariant, system: legacy|modern|both, constraint, pattern?, message?, severity: error|warn|info, enforced, projects[], tags[], notes?, version?, reviewed?, legacy_impl?, modern_impl?, origin}` where an impl is `{filename, lang, code}`.

Collection `validation` is seeded from `VALIDATION_LIBRARY` in `backend/seed_knowledge.py` (14 rules — shape 9 / policy 4 / invariant 1 — `origin: "SEED"`). `/api/rules?category=validation` remains the thin standards-table view; the library is the source of truth.

## Data contracts (shared surface between the two systems)
`GET /api/contracts?q=&kind=&status=&direction=` → `DataContract[]` (sorted by `code`)
- `q` matches `code`, `name`, `summary`, `owner`, `kind`, `status`, `producers[]`, `consumers[]`, `rules[]`, and `fields[].name/type/notes`.
- `kind` ∈ `table | view | endpoint | soap | event | file`; `status` ∈ `stable | draft | deprecated`; `direction` ∈ `legacy_to_modern | modern_to_legacy | bidirectional`.
- `GET /api/contracts/meta` → `{kinds[{key,label,count}], statuses[{key,count}], directions[{key,label}], policy[{title,detail}], total}`
- `GET /api/contracts/{code}` → single contract | 404

`DataContract` = `{id, code, name, kind, direction, owner, status, version, updated, summary, producers[], consumers[], fields[{name,type,required,notes}], rules[], legacy{filename,lang,code}, modern{filename,lang,code}, changes[{version,date,summary,breaking}], origin}`.

Seeded from `backend/datacontracts.py` (`CONTRACTS` = 8 entries DC-01…DC-08, `CHANGE_POLICY`, `CONTRACT_KINDS`, `DIRECTIONS`; `origin: "SEED"`). Read-only by design — the registry is reviewed in source control, not edited in the browser.

## Guided project checklists (per project, per user)
`GET /api/projects/{slug}/checklist` → `{project{slug,name,system,framework,repo,stack}, phases[], progress{done[],completed,total,percent}}`
- Every project gets three fixed phases in order: `architecture`, `standards`, `environment` (3 steps each, 9 total). Steps are generated at request time from the project record + its docs, so hand-created and imported projects both get a checklist with no seeding.
- Step = `{key,title,detail,est,verify,command,links[{label,to}],docs[{slug,title}],done}`. `verify` is the completion criterion shown to the reader; `command` is the system-specific terminal snippet (legacy: nuget/msbuild/iisexpress · modern: dotnet restore/build/run).
- `docs` are real articles attached by section (`architecture`, `standards`, `onboarding`) — never invented links.
- `POST /api/projects/{slug}/checklist/step` body `{step, done?}` → `{step, done, progress}`. Omitting `done` toggles. Unknown step → 400; unknown project → 404.
- Progress is per user in `checklist_progress` `{user_id, project_slug, done[], created_at, updated_at}`; one member never sees or alters another's ticks.

## Import (`POST /api/ingest`, `POST /api/ingest/github`) — maintainer only
`POST /api/ingest` body `{files: [{path, content}]}` — browser folder upload (webkitdirectory), analysed in-process.
`POST /api/ingest/github` body `{repo, ref?, path?}` — reads the code from GitHub server-side, then reuses the exact same analysis + persistence path as the folder upload.
- `repo` accepts `owner/repo`, `https://github.com/owner/repo`, a `.git` suffix, or a `…/tree/<ref>/<folder>` URL (the ref and folder are extracted from the link). Invalid input → 400; unsupported host (e.g. GitLab) → 400; single-file `/blob/` link → 400.
- `ref` defaults to the repository's default branch. `path` limits the scan to one folder.
- Public repositories need no credentials: the tree comes from one `/git/trees/{ref}?recursive=1` call and file text from `raw.githubusercontent.com` (no API rate-limit cost). If `GITHUB_TOKEN` is set in the backend environment, files are read through the contents API instead, which supports private repositories and raises the ceiling to 5,000 requests/hour.
- Limits are shared with the folder upload: only analysable extensions, `bin/obj/node_modules/packages` skipped, ≤400 KB per file, ≤300 files per repo read, ≤14M characters total. Exceeding a cap sets `truncated: true` rather than failing.
- Errors: 404 repository/branch/folder not found (or private without a token) · 403 token rejected · 429 anonymous rate limit exhausted · 422 no .NET files found at that location · 502 GitHub returned an unexpected status.
- Success = the ingest response plus `source: {repo, ref, path, url, files_read, files_skipped, truncated, authenticated}`.

## Access control (enforced)
- `api_router` is constructed with `dependencies=[Depends(current_user)]`, so **every** `/api` route requires a bearer token unless it is declared on `public_router`. Public routes are exactly: `GET /api/` (health), `POST /api/auth/signup`, `POST /api/auth/login`.
- `require_maintainer` (role ∈ `maintainer | owner`, default role is `engineer`) guards all content mutations: `POST /validation`, `POST /articles`, `PUT /articles/{slug}`, `POST /glossary`, `POST /rules`, `POST /projects`, `POST /ingest`, and `POST /feedback/{id}/status` (triage). Returns 403 with an actionable message.
- Any authenticated member may: read all content, create feedback, vote, and manage their own progress.
- Frontend mirrors the rule for honesty: non-maintainers do not see Import / New project / Suggest an edit / the sidebar add buttons; the dashboard shows `read-only · suggest a change` linking to Feedback.

## Search (`GET /api/search?q=<term>`)
- Auth required (api_router guard). Fans out over all nine content collections in parallel and returns ranked hits.
- Ranking weights per collection: title/name 100, identifier (doc_id, rule_id, code) 90, summary/intent 45–55, tags 40–45, body or code 20–30. Exact match ×1.6, prefix ×1.25, substring ×1.0.
- Response: `{ query, took_ms, count, total, facets: [{key,label,count}], results: [{type,label,hint,slug,system,excerpt,score}] }`. `type` ∈ article | rule | validation | snippet | translation | contract | deployment | term | project. `total` is the pre-limit match count; `count` is what was returned (max 60).
- `excerpt` is a shortened window around the first match in the field that scored highest; facets let the UI filter types client-side without another round trip.
- Empty `q` returns an empty result set (no error).

## Feedback (flags and improvement suggestions — auth required)
`GET /api/feedback?status=&kind=&target_type=&q=` → `FeedbackItem[]`
- Requires auth (so each item can report `voted` for the caller).
- Ordering: triage order (`open → triaged → accepted → declined`), then by `vote_count` desc, newest first within a group.
- `q` matches `message`, `target_label`, `target_ref`, `category`, `author_name`, `author_email`.

- `GET /api/feedback/meta` → `{total, statuses[{key,count}], kinds[{key,count}], target_types[{key,count}]}`
- `GET /api/feedback/targets` → `{standards[{ref,label,hint}], architecture[{ref,label,hint}]}` (coding rules + all articles) — drives the flag dialog.
- `POST /api/feedback` `{kind, target_type, target_ref, target_label?, category?, message, severity?}` → item
  - `kind` ∈ `outdated | improvement`; `target_type` ∈ `standard | architecture`; 400 on unknown values, missing `target_ref`, or `message` shorter than 10 chars.
  - Author is auto-voted (`vote_count: 1`, `voted: true`); `status` starts `open`.
- `POST /api/feedback/{id}/vote` → toggles the caller's vote, returns the updated item (404 on unknown/invalid id). Votes are per-user and isolated.
- `POST /api/feedback/{id}/status` `{status, note?}` → triage; `status` ∈ open/triaged/accepted/declined (400 otherwise). Records `triaged_by` + `status_note`.

`FeedbackItem` = `{id, kind, target_type, target_ref, target_label, category?, message, severity?, status, status_note?, vote_count, voted, author_name, author_email, created_at}`.

Deep links: `/feedback?type=standard|architecture&ref=<rule_id|slug>&label=<title>` opens the dialog pre-filled (used by the "Flag this standard" link in the rulebook and "Flag as outdated" on every article).

## Learning snippets (bad vs standard)
`GET /api/snippets?q=&category=&system=` → `LearnSnippet[]` (sorted by `code`)
- `q` matches `code`, `rule`, `title`, `category`, `instead`, `why_bad[]`, `tags[]`, and both code bodies.
- `system` is inclusive: `?system=legacy` returns `legacy` **and** `both`.
- `GET /api/snippets/categories` → `[{key, label, count}]`
- `GET /api/snippets/{code}` → single snippet | 404

`LearnSnippet` = `{id, code (SN-01…), rule (CS-0NN), title, category, system, why_bad[], instead, tags[], bad {filename,lang,code}, standard {filename,lang,code}, origin}`.

Seeded from `backend/snippets.py` (`SNIPPETS`, 18 pairs — **one per coding standard CS-001…CS-018**, enforced by test; `SNIPPET_CATEGORIES`, `origin: "SEED"`). Read-only: the UI withholds `standard` until the reader reveals it, but both bodies ship in the payload.

## Deployment flows (read-only runbooks)
`GET /api/deployments` → `{stages: [{key, label}], flows: DeploymentFlow[]}` — stages in canonical order: `build, artifacts, gate, database, deploy, verify, rollback`; flows sorted legacy then modern.
- `GET /api/deployments/{slug}` → single flow | 404
- Source of truth: `backend/deployments.py` (`STAGES`, `FLOWS` = `legacy-iis`, `modern-containers`). Read-only by design — a runbook is an engineering decision, edited in source.
- Flows store **only** stage keys; `_enrich_flow()` attaches the canonical `label` at read time, so a flow stage is always `{key, label, steps[]}`.

`DeploymentFlow` = `{id, slug, name, system: legacy|modern, stack, cadence, duration, rollback_window, downtime, summary, stages[]}` where a step is `{title, detail, command?, lang?, checkpoint?, warn?}`.

## Translation patterns (legacy → modern)
`GET /api/translations?q=&category=` → `Translation[]`
- `q` searches `code`, `pattern`, `intent`, `tags`, `category`, and both code bodies.
- `GET /api/translations/categories` → `[{key, label, count}]`
- `GET /api/translations/{code}` → single pattern | 404

`Translation` = `{id, code (TR-01…), pattern, category: ui|data|http|lifecycle|di|security|validation|state|async, intent, effort: S|M|L, risk: low|medium|high, tags[], legacy {filename, lang, code}, modern {filename, lang, code}, steps[], gotchas[], origin}`.

Seeded from `backend/translations.py` (`TRANSLATIONS`, 12 patterns, `origin: "SEED"`). Read-only by design — a translation is a curated engineering decision, edited in source.

## Codebase import (auth required)
- `POST /ingest` `{files: [{path, content}]}` → `{stats, findings[], projects[], articles[]}`
  - Browser reads a folder (`webkitdirectory`) and posts text files only (`.cs`, `.csproj`, `.sln`, `.config`, `.json`, `.cshtml`, `.aspx`, `.sql`, `.md`, `.xml`); `bin`, `obj`, `node_modules`, `.git`, `packages`, `dist`, `build` are skipped. Limits: 6000 files / 14M chars.
  - Returns 400 when no files are sent, 422 when nothing .NET-recognisable is found.
  - `stats` = `{files, source_files, lines, projects, solutions[], by_extension{}}`
  - `findings[]` = `{key, label, count, examples[], risk}` — `risk: true` marks documented failure patterns (HttpContext.Current, ViewState coupling, blocking async, SQL concatenation).
  - Side effects: upserts a `projects` doc per `.csproj` (framework from `TargetFramework`/`TargetFrameworkVersion`, system legacy|modern) and upserts generated `articles` (per project: architecture + setup; plus one repo-wide scan doc) with `origin: "IMPORTED"`, `project: <name>`, `doc_id: KB-8xxx`.
  - Idempotent: re-importing the same folder updates those docs in place (`created: false`) instead of duplicating.

## Project ↔ doc linkage
Articles may carry `project: <project name>`. `GET /projects/{slug}` returns docs where `project == name` OR (`project` missing AND `system ∈ {project.system, "both"}`), so seeded and imported docs coexist.

## Contract exports (local development downloads)
`GET /api/contracts/{code}/schema.json` → JSON Schema 2020-12 document, `Content-Type: application/schema+json`, `Content-Disposition: attachment`.
`GET /api/contracts/{code}/schema.sql` → T-SQL `CREATE TABLE` script, `Content-Type: application/sql`, `Content-Disposition: attachment`.
- Both are auth-guarded and generated in `backend/contract_export.py` from the stored contract record only, so an export can never drift from the documented shape.
- JSON Schema: `properties` per field with mapped type/format (`nvarchar(160)` → `string` + `maxLength`, `uniqueidentifier` → `string`/`uuid`, `decimal(18,2)` → `number`, `bit` → `boolean`, `yyyymmdd` → `string` + pattern), `required` from the field flags, notes become `description`, plus `x-sourceType` and an `x-devatlas` block (code, kind, status, version, owner, direction, producers, consumers, rules). `additionalProperties` is `true` for `endpoint`/`event`/`soap` (consumers must tolerate unknown fields) and `false` for `table`/`view`/`file`.
- SQL DDL: only for `table` and `view` → otherwise **400**. Table names are sanitised to valid identifiers (`Order / OrderLines` → `Order_OrderLines`). The first required `*Id` field becomes the PRIMARY KEY, `int IDENTITY` keeps its identity seed, `rowversion` is emitted without nullability, and column notes + compatibility rules are appended as comments. The drop statement ships commented out so nothing destructive runs by accident.
- Filenames: `{code}-{name-slug}.schema.json` / `{code}-{name-slug}.sql`.
- `CORS` now exposes `Content-Disposition` so the browser can use the server-provided filename cross-origin.
- The UI downloads via `fetch` + Blob (not a bare link) because the bearer token must travel in a header.

## Impact graph (`GET /api/contracts/graph`)
Auth required. Built in `backend/impact.py` from the contract registry plus the project catalogue.
- Scope: contracts of kind `table`, `view`, `soap` whose owner system is `legacy` or `both` (`direction` = `legacy_to_modern` / `bidirectional`). Modern-owned endpoints, events and file batches are excluded — this view is the legacy surface modern services read.
- Consumers are the contract's `consumers[]`, each classified `legacy | modern | unknown` by matching the name against `projects.name`. Unresolvable names are kept and reported as `unknown` — an unidentified consumer is still a consumer.
- Risk tier per interface: `high` = deprecated (frozen) or draft while already consumed · `medium` = stable but has a breaking change on record · `low` = stable and never re-shaped.
- Response: `{interfaces[], services[], edges[], summary}`. `interfaces[]` = `{code,name,kind,kind_label,status,version,owner,direction,owner_system,producers,legacy_producers,consumers[{name,system,slug}],modern_consumers,legacy_consumers,unknown_consumers,breaking_changes,risk,updated}`; `edges[]` = `{from(code),to(service),system,risk,breaking}` (one per consumer); `summary` = `{interfaces,services,modern_services,unclassified_services,edges,high_risk,breaking_changes,sql,soap}`.
- Interfaces are ordered high → medium → low risk, then by code, so the UI can render "review these first" without re-sorting.
- UI: a `Registry | Impact graph` toggle on `/contracts`; the graph renders as an SVG flow (legacy interface → consuming service) on large screens and as stacked cards below `lg`, with SQL/SOAP filters and click-through to the contract detail.

## Stored procedures (`GET /api/projects/{slug}/procedures`)
Auth required, generated at request time from `backend/procedures.py` — no seeding step, so every legacy project renders immediately.
- Returns `{project{slug,name,system}, procedures[], note, summary}`; unknown slug → 404.
- `procedures[]` = `{project_slug,name,purpose,criticality(critical|high|medium),status(rewritten|partial|not-started),called_by[],tables[],contract,parameters[{name,type,direction}],returns,legacy_lang,legacy_code,modern{service,entry,flow,note,lang,code},notes[]}`.
- `criticality` is ordered critical → high → medium so the most dangerous procedure is first; `contract` links to the data contract entry that owns the shape.
- `modern` is the replacement path: owning service, the request entry (endpoint or event), the internal flow, and the code that actually runs. `not-started` entries carry the current workaround instead of a rewrite.
- `summary` = `{total,critical,rewritten,partial,not_started,coverage_percent}`; coverage counts a `partial` rewrite as half done.
- Modern projects return `procedures: []` with a note that stored procedures belong to the legacy side — never a 404 or an error.
- UI: a `Stored procs` tab on `/projects/:slug`, shown only when `project.system === "legacy"`.

## Service graph (`GET /api/architecture/service-graph`)
Auth required. Static runtime topology from `backend/servicegraph.py` — no DB read, because service-to-service wiring is architecture, not content.
- Returns `{services[], edges[], libraries[], summary, note}`.
- `services[]` = `{key,name,kind(ui|api|worker|gateway|boundary),kind_label,column,row,stack,description,responsibilities[],external}`. `column`/`row` are explicit so the client renders a deterministic layout instead of a force simulation.
- `edges[]` = `{from,to,from_name,to_name,channel(endpoint|event),async,labels[],contract,contract_name,note,external}` — one row per service **pair**; a caller hitting two endpoints on the same service is one edge with two labels, never overlapping arrows.
- `external: true` marks an edge that leaves the modern estate (the legacy `Billing.Integration` consumer); the boundary is drawn as its own dashed node so the graph does not imply the event stops inside .NET 8.
- `libraries[]` = `{name,used_by[],note}` — compile-time project references (`ApplicationCore`, `Infrastructure`, `BlazorShared`). They are deliberately **not** service nodes: a project reference is not a network hop.
- `summary` = `{services,edges,sync,async,external,contracts[{code,name}]}`; summaries exclude external edges from the modern counts, and every cited contract code exists in the registry.
- UI: `/service-map` page (nav entry "Service map"). Solid violet = HTTP, dashed violet = event, dotted grey = crosses to legacy; hovering or focusing a service highlights its edges and fades the rest; selecting one opens a panel with callers, outbound calls and the contract on each edge. Below `lg` the graph becomes a stacked per-service connection list.

## Migration coverage (`GET /api/coverage/migration`)
Auth required. Aggregated by `backend/coverage.py` from the documented migration status of legacy assets — it invents nothing.
- An **asset** is a stored procedure (status from `procedures.py`) or a legacy interface with a recorded modern path.
- Scoring: `rewritten` = 1.0, `partial` = 0.5, `not-started` = 0.0. `overall.percent` = round(Σweight / total × 100); `weighted` exposes the raw sum so the number is auditable.
- Response: `{overall{percent,total,mapped,partial,not_started,weighted}, by_area[], items[], remaining[], note}`.
- `by_area[]` = `{key,label,total,mapped,partial,not_started,percent}` for `procedures` (Stored procedures) and `interfaces` (Legacy interfaces), ordered lowest coverage first.
- `items[]` = `{name,area,project_slug,project,status,status_label,weight,percent,contract,note,link}` ordered lowest weight first; `remaining[]` = the same rows filtered to anything not fully mapped, so gaps cannot be hidden inside an average.
- `contract` links an asset to the data contract that owns its shape; `link` deep-links to the project or contracts page.
- UI: `/coverage` page (nav entry "Migration coverage") — coverage ring for the headline %, per-area bars, a "still to migrate" list and a full asset table.

## More import sources (maintainer only)
All three reuse the exact analysis + persistence of `POST /api/ingest`; success is the ingest response plus `source`.
- `POST /api/ingest/archive` multipart field `file` = a `.zip` (≤25 MB, ≤20,000 entries). Read in memory, never extracted; a single shared top folder (GitHub/Bitbucket "Download ZIP") is stripped; `..` paths, encrypted entries and non-candidate files are skipped. 400 not a zip / wrong extension · 413 too large · 422 no .NET projects. `source = {kind: "archive", name, files_read, files_skipped, truncated}`.
- `POST /api/ingest/bitbucket` `{repo, ref?, path?}`. `repo` = `workspace/repo`, `https://bitbucket.org/workspace/repo`, or a `…/src/<ref>/<folder>` link. Shallow `git clone` over https. Private repos use `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD`, or `BITBUCKET_TOKEN` (access token). Non-bitbucket.org hosts → 400 (use the Git URL source for Bitbucket Server).
- `POST /api/ingest/git` `{url, ref?, path?}`. Any `https://` clone URL (GitLab, Azure DevOps, Bitbucket Server, self-hosted). ssh/git/file/http URLs and URLs with embedded credentials → 400; host outside `GIT_ALLOWED_HOSTS` (when set) → 403. Private repos use `GIT_HTTP_TOKEN` (Bearer) or `GIT_HTTP_USERNAME` + `GIT_HTTP_TOKEN` (Basic).
- Clone rules (both git sources): depth 1, single branch, blobs >400 KB filtered, no credential prompts, symlinks not followed, 120 s timeout, temp folder always removed. `ref` must be a plain branch/tag name; `path` must be relative. A folder import still includes `Directory.Build.props` files above it.
- Errors: 404 repository/branch/folder not found or private without credentials · 403 credentials rejected or host not allowed · 422 no .NET projects · 502 other clone failure · 504 clone timeout.
- `source = {kind: "git" | "bitbucket", repo, host?, ref, path, url, files_read, files_skipped, truncated, authenticated}`. Credentials never appear in the response.
- Framework detection now also reads `Directory.Build.props` (nearest first); an SDK-style project with no resolvable TFM is reported as `.NET (SDK-style)`, system `modern`.

## Admin (owner only) and sign-up policy
Router `admin_router` (`/api/admin`, `Depends(require_owner)`): 401 without a token, 403 for engineer/maintainer.
- `GET /api/auth/config` (public) → `{signup_mode, allowed_domains[], import_sources[]}`. No secrets.
- `POST /api/auth/signup` accepts optional `invite_code`. `signup_mode`: `open` (anyone, role engineer) · `domain` (email domain in `allowed_domains`, or a valid invite) · `invite` (valid invite required). Invite rules: single use, not revoked or expired, and when the invite has an email it must match. The new account takes the invite's role; otherwise `engineer`. Policy failures → 403.
- `POST /api/auth/login` → 403 for a deactivated account; records `last_login_at`. Tokens carry `sv` (session version); `current_user` → 401 when the account is deactivated or `sv` no longer matches. Token lifetime = `session_days` from settings.
- `GET /admin/users?q=` → `AdminUser[]` = `user + {active, origin, created_at, last_login_at}` (never the password hash).
- `PUT /admin/users/{id}` `{role?, active?}` → `AdminUser`. Bumps the target's `session_version` (signs them out). 400 on yourself · 400 if it would leave no active owner · 404 unknown id. Audited as `user.role` `{from,to}` / `user.activate` / `user.deactivate`.
- `GET /admin/settings` → `{signup_mode, allowed_domains[], session_days (1-90), import_sources[], updated_at, updated_by}`; `PUT /admin/settings` with any subset. Domains are lower-cased and validated; `domain` mode needs at least one domain (400). Audited as `settings.update` with a `{field: {from,to}}` diff. Disabled `import_sources` make the matching `/api/ingest*` route return 403.
- `GET /admin/invites` → `Invite[]` = `{id, code, email|null, role, created_at, expires_at, created_by, used_at, used_by?, revoked_at, status: pending|used|revoked|expired}`. `POST /admin/invites` `{email?, role, days (1-30)}` → 409 if the email already has an account. `DELETE /admin/invites/{id}` revokes (400 if used). Audited `invite.create` / `invite.revoke`; sign-up with an invite logs `invite.accept`.
- `GET /admin/audit?action=<prefix>&limit=` → newest first, `{id, at, action, target, detail, actor_id, actor_name, actor_email}`. Imports are logged as `import.<folder|archive|github|bitbucket|git>` with project names and counts.
- `GET /admin/summary` → `{users, active, by_role{engineer,maintainer,owner}, pending_invites}`.
- Bootstrap: emails in `BOOTSTRAP_OWNERS` are promoted to owner at startup only while no active owner exists (`user.bootstrap_owner`).
Collections: `settings` (single doc `_id: "app"`), `invites`, `audit`; `users` gains `active`, `session_version`, `last_login_at`.

## Code map (deep code documentation)
Every import also builds a code map (`backend/code_index.py`, tree-sitter C# parser) for the imported codebase. Projects from that import carry `codebase`.
- `GET /api/projects/{slug}/code` → `{codebase, name, stats, generated_at, generated_by, types: CodeTypeSummary[], views: [{path,name,kind}]}` · 404 when the project has no code map yet.
  `stats = {files, view_files, script_files, types, methods, properties, actions, calls_resolved, calls_external, front_end_links, links_unresolved, ajax_calls, parse_errors, layers{}}`.
- `GET /api/projects/{slug}/code/type?id=<full name>` → `CodeType` = `{id, name, kind, namespace, file, files[], line, layer, bases[], base_types[], implemented_by[], attributes[], dependencies[], used_by[], controller?, area?, markup?, members[]}`.
  `layer` ∈ Controller | Razor page | Web Forms page | Service | BAL | DAL | Interface | Model | Validation | Infrastructure | Other.
  Member = `{id, kind, name, signature, line, params?, return_type?, type?, modifiers[], attributes[], is_action?, http?{verbs[],routes[]}, results?[], calls?[], called_by[], ui_callers[]}`.
  `results` (controller actions / Razor Pages): `{kind: view|partial|redirect_action|redirect_page|json|ok|…, view?, targets?[], target_label?, line}`.
  `calls`: `{label, line, targets[], confidence: exact|interface|likely|ambiguous|external, via?, creates?}`; `called_by`: `{id, label, line, confidence, kind: call|new|redirect}`;
  `ui_callers`: `{id (view path), label, line, kind: "ui", ui_kind: actionlink|url_action|form|tag_helper|page_link|href|ajax|fetch|page_method|event|lifecycle|page_handler|child_action|postback, view}`.
- `GET /api/projects/{slug}/code/view?path=` → `CodeView` with `kind` (view, partial, layout, viewstart, razor_page, component, webform, user_control, master_page, web_service, handler, script), `model`, `layout`/`layout_resolved`/`layout_source`, `partials[]`, `components[]`, `controls[]` (Web Forms Register Src), `links[]` (each with resolved `targets[]` or `view_target`), `events[]` (server control events → handler targets), `code_behind_type`, `rendered_by[]`, `used_as_layout_by[]`, `used_as_partial_by[]`.
- `GET /api/projects/{slug}/code/search?q=` → `[{type, member, view?, label, layer}]` (max 100).
- `GET /api/projects/{slug}/code/export.md` → the full deep doc as Markdown (attachment).
- Each import also writes the KB article `<codebase>-code-map` (layers + controller/action/view table).
- Storage: `code_types`, `code_views`, `code_meta` keyed by `codebase`, replaced on every re-import. Only names, signatures, line numbers and relationships are stored: no method bodies.
- Ingest now also reads `.master .asmx .ashx .razor .vbhtml` and your own `.js` (vendor libraries such as jquery*, bootstrap*, *.min.js, lib/ are skipped).

## Analyse without saving (and PDF report)
Analysis runs in memory and writes nothing to MongoDB until someone confirms a save.
- Signed in (any role): `POST /api/analyze` `{files, project?}`, `POST /api/analyze/archive` (multipart `file`, `project?`), `POST /api/analyze/github|bitbucket` `{repo, ref?, path?, project?}`, `POST /api/analyze/git` `{url, ref?, path?, project?}` → `AnalysisEnvelope = {analysis_id, expires_in, saved: false, can_save, source, target, result}`.
  `result = {name, stats, findings[], truncated, projects[], docs_preview[], code: {stats, classes[], methods_block, views[]}}`. `can_save` is true for maintainers and owners.
- `GET /api/analysis/{id}` (only the person who ran it) · `GET /api/analysis/{id}/report.pdf` (attachment) · `DELETE /api/analysis/{id}` discards.
- `POST /api/analysis/{id}/save` (maintainer/owner) is the confirmed step: same persistence and audit as `/api/ingest*`, then the analysis is dropped. 404 when expired or not yours.
- Public, no sign-in (small apps): `POST /api/public/analyze` `{files}` and `POST /api/public/analyze/archive` (multipart) → envelope with `can_save: false`; `GET /api/public/analysis/{id}/report.pdf`. Limits: 400 source files / ~4 MB text, 5 MB zip, 10 runs per hour per client address → 413 / 429. Owners switch it off with setting `public_analysis` (403 when off); `/api/auth/config` exposes it. Public analyses can never be saved.
- Analyses live 30 minutes in the API process (max 3 per person, 30 total) and are lost on restart.

## Ask the codebase

- `POST /api/projects/{slug}/ask` (signed in) `{question (3-1000 chars), history?: [{role, content}] (max 12)}` → `{answer, chain: [{node, step}], related: [node], confidence: high|medium|low, follow_ups: [str], refs: {nX: {kind: method|property|view|doc, id, type?, label, file, line, layer}}, ai, model, project, codebase}`. `answer` cites nodes as `[nX]`; every node in `chain`/`related` exists in `refs`.
- 404 when the project has no code map; 429 after 40 questions per user per hour; AI errors map to 502/503 with a readable detail.
- AI is used only when setting `ai_enabled` is on and `ANTHROPIC_API_KEY` is set (`/api/auth/config` exposes `ai`). Otherwise `ai: false` and the chain is a code-map walk. Each AI call is logged in `ai_usage` (user, project, tokens), never the source.
- Providers: setting `ai_provider` (anthropic | gemini | ollama), `ai_model` (blank = default), `ollama_url`, `allow_user_keys`. `/api/auth/config` adds `ai_provider`, `ai_user_keys`, `ai_providers[{id, label, model, user_key}]`.
- Own key: headers `X-AI-Provider` (anthropic | gemini), `X-AI-Key`, optional `X-AI-Model`. Used for that request only, never stored or logged. 403 when owners turned own keys off, 400 for an unsupported provider, a malformed key, or a key the provider rejects. The response adds `provider` and `own_key`.
- Code map members carry `data_access: [{kind: write|read|proc, target, via: sql|string|ef, line}]`.

## Roslyn code model and local solution import

- Every import and analysis uses the Roslyn analyzer when it is built (`tools/DevAtlas.Analyzer`), else the built-in parser. `stats.engine` is `roslyn` or `tree-sitter`; `stats.engine_note` says why it fell back. Uploaded, zipped and cloned code is analysed source-only (no MSBuild).
- `GET /api/local/config` (maintainer/owner) → `{enabled, roots[], roslyn}`.
- `POST /api/analyze/local` and `POST /api/ingest/local` (maintainer/owner) `{path, restore?: false, project?}`. `path` is a `.sln`, `.slnx`, `.csproj` or folder on the API machine inside `LOCAL_IMPORT_ROOTS`. 403 when local import is off or the path is outside the roots; 404 when it doesn't exist; 503 when the analyzer isn't built; 502 when the analysis fails. Same envelopes as the other analyse/ingest calls; saving an analysis reuses its compiler model.
- `GET /api/projects/{slug}/code` adds `engine` and `model: {engine, tool, warnings[], projects[], di[], entry_points[]}` (see `tools/DevAtlas.Analyzer/README.md`).
- Roslyn-mapped types add `project`, `symbol`, `all_bases`, `registered_as[{service, lifetime, container, file, line}]` and `registrations[{implementation, lifetime, container, factory, file, line}]`; members add `symbol`, `implements`, `overrides`, `file`; calls into framework or package code add `api` (`Type.Method`) and `api_type`.

## Entry-point inventory

- Every import and analysis builds it. `code.stats.entry_points` (count) and `code.stats.entry_points_open` (HTTP entry points with no auth found).
- `GET /api/projects/{slug}/code/entries` (signed in) → `{codebase, name, engine, generated_at, summary, entries[], labels: {groups, kinds}}`. `summary` is null for code maps made before this feature (re-import to fill it).
- Entry: `{id, kind, group: web_ui|http_api|service|background|startup, label, verbs[], routes[], handler (member id)|null, type|null, view|null, file, line, project, auth, csrf?, trigger?, schedule?, notes?, contract?}`.
- `auth`: `{status: open|anonymous|authenticated|roles|policy|custom|key, roles[], policies[], schemes?[], source, detail}`; `null` for startup/pipeline entries and non-HTTP jobs. `csrf` is set only for MVC actions with explicit POST/PUT/DELETE/PATCH verbs.
- `summary`: `{total, groups, kinds, auth (counts over network-reachable kinds), open_network, unprotected_posts, globals[{scope, ...auth}], notes[], truncated}`. At most 5000 entries.
- Analyse envelopes add `result.code.entry_summary` and `result.code.entries` (first 1500).

## Database surface

- Every import and analysis builds it: `code.stats.db_objects`, `code.stats.db_procedures`. Analyse envelopes add `result.code.db_summary` and `result.code.db_objects` (first 800, 20 usages each).
- `GET /api/projects/{slug}/code/database` (signed in) → `{codebase, name, generated_at, summary, contexts[], objects[]}`; `summary` is null for code maps made before this feature.
- Object: `{key, kind: table|view|procedure|function|trigger|table_type, schema, name, database, file, line, sources[sql|edmx|ef], defined, columns?[{name, type, nullable, pk?, identity?}], foreign_keys?[{columns, table, ref_columns}], parameters?[{name, type, direction: in|out, readonly?}], returns?, on_table?, reads?[], writes?[], execs?[], used_by[{member, type, label, layer, kind: read|write|exec, via: ado|dapper|sqlhelper|ef|ef-sql|sql|string|edmx, file, line, project}], via_procedures[{name, kind, access}], called_by_procedures?[], entities?[{entity, entity_id, context, set}], counts}`.
- `summary`: `{databases[{name, source: sqlproj|scripts|edmx|dbcontext, path}], tables, views, procedures, functions, triggers, contexts, usages, procedures_called_from_code, procedures_unused, called_not_defined, tables_written_by_code}`. At most 5000 objects and 400 usages per object.
- `contexts`: `[{id, name, file, line, project, sets[{name, entity, entity_id, table, how}]}]`.
- `GET /api/projects/{slug}/procedures` (the hand-written list) is kept for seeded projects without a code map.

## .NET 8 readiness

- Every import and analysis builds it: `code.stats.readiness_score`; analyse envelopes add `result.code.migration`.
- `GET /api/projects/{slug}/code/migration` (signed in) → `{codebase, name, generated_at, projects[], summary}`; `summary` is null for code maps made before this feature.
- `GET /api/projects/{slug}/code/migration.pdf` → the management PDF (score, effort, per-project table, findings with evidence, how it is calculated). 404 until the codebase is re-imported.
- Project: `{name, path, framework, framework_family: framework|modern|standard|multi|unknown, sdk_style, kind, files, lines, score (0-100), band {id: ready|moderate|significant|rewrite|modern, label, meaning}, effort {size: S|M|L|XL|-, label, days, range [low, high]}, blockers, categories[], findings[]}`.
- Finding: `{id, category, title, severity: blocker|high|medium|low, count, days, todo, evidence[{file, line, text}] (max 10)}`.
- Summary: `{projects, legacy_projects, modern_projects, score, band, effort|null, blockers, projects_by_band, top_categories [[category, projects]], method {score, bands[], effort, effort_bands[], caveat}}`.

## Migration assistant (phase 0)

All under `/api/migration`, signed in. Writes need a maintainer or owner and are audited (`migration.plan_create|plan_update|plan_delete|item_create|item_update`). When owner setting `migration_assistant` is false, everything except `status` answers 403.

- `GET /status` → `{enabled, target_frameworks: ["net10.0"], ready, issues[], tools {git, dotnet_sdks[], net10_sdk, analyzer}, workspace {path, exists, writable, configured}, local_roots[]}`; engineers get `ready` and tool flags only (no machine paths).
- `GET /portfolio` → `{codebases[{codebase, name, project, mapped_at, engine, scored, score, band, effort, blockers, projects, legacy_projects, kinds[], plan{id, name, status}|null}], summary{codebases, scored, with_plan, legacy_projects, blockers, effort_days[low, high]}}`.
- `GET /plans`; `POST /plans {project, name?, target_framework: "net10.0", notes?}` (404 no code map, 409 an open plan exists, 422 other targets); `GET|PATCH|DELETE /plans/{id}` (`PATCH {name?, status: draft|active|paused|done?, notes?}`; delete removes its items, runs and parity results).
- Plan: `{id, name, project, codebase, target_framework, status, notes, waves[], strategies{}, baseline{score, band, effort, blockers, at}|null, created_at, created_by, updated_at, updated_by, counts{items, done, runs, parity}}`.
- `GET|POST /plans/{id}/items` (`{title, kind: entry_point|project_prep|project_convert|manual, project?, entry_id?, wave, strategy: in_place|strangler|rebuild|undecided, estimate_days?, owner?, notes?}`); `PATCH /items/{id}` (`status: todo|in_progress|in_review|done|blocked|wont_do`, `actual_days`, `pr_url` (https only), …).
- `GET /plans/{id}/runs`, `GET /plans/{id}/parity` → lists (empty until phases 2 and 4 write them).

## Classic ASP

- `.asp`, `.inc` and `.asa` are imported. A classic ASP site with no project file becomes a project (`framework: "Classic ASP"`, `system: "legacy"`).
- Code map views add kinds `classic_asp`, `asp_include`, `global_asa`; includes are `partials` (with `resolved`), includers are `used_as_partial_by`, links have kinds `asp_href|asp_form|asp_redirect|asp_transfer|asp_execute` with `view_target`. Each carries `asp: {language, lines, site, posts, functions[{name, kind, params, line, end_line, calls[]}], classes[], com[{progid, var, line}], data[{kind: read|write|proc, target, via: "ado", line}], session[{scope: Session|Application, key, access: read|write, line}], request[{source, name, line}], guards[], guarded_by[{key, in}], windows_auth_any, dynamic[{call, line}], sql_injection[{line, text}], on_error_resume_next, all_includes[], uses_functions[]}`.
- `code.stats.asp_pages`, `code.stats.asp_includes`; entry kind `classic_asp_page` (group `web_ui`, route relative to the site root, auth from the guard: `authenticated` with source `Session("Key") check in <file>`, or Windows authentication, else `open`).
- Database usages from ASP carry `member: null, type: null, view: <path>, layer: "Classic ASP"`.
- Readiness projects of kind `Classic ASP site` with findings `asp-pages`, `asp-com`, `asp-ado`, `asp-sql-injection`, `asp-dynamic`, `asp-session`, `asp-on-error`.

## Dependency graph

- `GET /api/projects/{slug}/code/dependencies` (signed in) → `{codebase, name, generated_at, nodes[], edges[], order[{layer, projects[]}], summary}`; `summary` null before a re-import.
- Node: `{id (project path, or "asp:<site>"), name, kind, framework, family, score, band, effort, lines, solutions[], layer, depends_on[], used_by[], dependents_total, in_cycle, shared, blocked_by[]}`.
- Edge: `{from, to, type: project|assembly, evidence, cross_framework, in_cycle}` (from depends on to).
- Summary: `{projects, references, layers, cycles[{projects[]}], shared_libraries, dll_references, cross_framework, apps, isolated, most_depended_on[{id, name, dependents}]}`. Analyse envelopes add `result.code.deps`; `code.stats.dependency_layers`.

## Migration assistant (phase 1: strategies, waves, work items, export)

- `POST /api/migration/plans/{id}/generate {replace?: false}` (maintainer) → plan + `{created, kept}`. 409 when the codebase has no readiness (re-import) or generated items exist and `replace` is false. Plans now carry `strategies[]`, `waves[]`, `generated_at`, `plan_summary {projects, to_migrate, waves, items, days, truncated, by_strategy}`.
- Strategy: `{project, path, kind, framework, score, effort_days, strategy: in_place|strangler|rebuild|done, recipe, label, target, automated, reasons[], prerequisites[], confidence, wave, override?, override_note?}`.
- Wave: `{wave (0 = prepare), name, projects[], days, goal}`.
- `PUT /api/migration/plans/{id}/strategies {path, strategy: in_place|strangler|rebuild, note?}` (maintainer); choosing the recommended strategy clears the override.
- Work items add `source: generated|manual`, `recipe`, `issue_url`, `detail {entry_kind, route, verbs, auth, auth_source, handler, view, file, line, touches[], prerequisites[], reasons[], target, entry_points}`.
- `GET /api/migration/plans/{id}/export.csv` (columns wave, kind, title, project, strategy, recipe, estimate_days, status, owner, route, auth, touches, issue_url, pr_url); `GET /api/migration/plans/{id}/plan.pdf` (409 before generation).
- `POST /api/migration/plans/{id}/export/github {repo: "owner/name", labels?, waves?, statuses?, limit?: 100}` (maintainer) → `{created, skipped, issues[], error|null}`; 400 bad repo, 503 no GITHUB_TOKEN, 403/404 from GitHub before anything was created; a refusal part-way returns what was created plus `error`. Only items without `issue_url` are sent.
- `POST /api/migration/plans/{id}/export/jira {project_key: "SHOP", issue_type?: "Task", labels?, waves?, statuses?, limit?}` and `POST /api/migration/plans/{id}/export/azure-boards {organization, project, work_item_type?: "Task", tags?, area_path?, iteration_path?, waves?, statuses?, limit?}` (maintainer, 6.5) → same shape as the GitHub export and the same skipping; 400 bad names, 503 when the settings are missing. Jira uses REST v2 with the body as wiki markup and stores `<JIRA_URL>/browse/<KEY>`; Azure Boards uses a JSON Patch create with an HTML description (escaped) and stores the work item's web link. `integrations.py`: `create_jira_issues(...)`, `create_boards_items(...)`, `jira_text(md)`, `boards_html(md)`.
- `GET /api/migration/integrations` → `{github, azure_devops, bitbucket, bitbucket_server, jira}` booleans: which settings are present (never values).

## Migration assistant (phase 2: preparation runs)

- `POST /api/migration/plans/{id}/runs {source_path, item_ids?: [], steps: [sdk_style|retarget|multitarget|code_fixes], rules?: [httpcontext|appsettings|binaryformatter], build?: true, tests?: false}` (maintainer) → run (status `queued`). 409 before the plan is generated or while another run of the plan is queued/running; 403 when `LOCAL_IMPORT_ROOTS` is unset or the folder is outside it; 404 missing folder; 400 when no chosen item belongs to a project; 422 unknown step or rule. Without `item_ids` the run covers every project with a strategy other than `done`. Saves `plan.source_path` (plans also prefill it from the last local import).
- Run: `{id, plan_id, status: queued|running|succeeded|build_failed|no_changes|failed|discarded, steps, rules, source_path, branch, projects[], item_ids[], build_requested, tests_requested, started_at, finished_at, started_by, error?, workspace {mode: worktree|snapshot, repo, worktree, prefix, base}, results[{step, changed[], notes[]}], build {ok, errors[], error_count, seconds, targets[], tests? {ok, failed, passed}} | null, commit, stat, files_changed, diff_truncated, pr_url?}`. `succeeded` = committed and (if requested) built.
- `GET /api/migration/plans/{id}/runs` (signed in) → runs, newest first, without `diff` and `log`. `GET /api/migration/runs/{id}` → run with `diff` (≤ 400 KB) and `log` (live while running).
- `GET /api/migration/runs/{id}/patch` → `git format-patch` text (404 without a commit or after discard).
- `POST /api/migration/runs/{id}/pull-request {title?}` (maintainer) → run with `pr_url`. Only `succeeded` runs in worktree mode whose origin `integrations.parse_remote(url)` recognises: GitHub, Azure DevOps (dev.azure.com, ssh.dev.azure.com, *.visualstudio.com), Bitbucket Cloud, or Bitbucket Data Center on `BITBUCKET_SERVER_URL`'s host (409 otherwise); 503 when that host's token is missing (checked before pushing); 403/502 when the push or the host fails. `integrations.open_pull_request(remote, head, base, title, body)` → PR web URL. Pushes the branch, opens a **draft** PR against the origin's default branch, sets linked items to `in_review` with `pr_url`. Idempotent once `pr_url` is set.
- `POST /api/migration/runs/{id}/discard` (maintainer) → status `discarded`; removes the worktree and local branch (409 while running).
- Runs still queued/running when the API starts are marked `failed`. Audit actions `migration.run_start`, `migration.run_discard`, `migration.pull_request`.

## Migration assistant (phase 3: convert to .NET 10)

- `POST /api/migration/plans/{id}/runs` also takes steps `scaffold|rewrite|build_fix` and `base_run_id?` (start from that run's branch; 400 when it has no commit or was discarded). Runs gain `kind: prepare|convert` and `base_branch`.
- Convert runs add `net10 {net10_projects[{project, new_project, shape: web|worker|console|desktop|library, sdk, lines, skipped}], net10_targets[], smoke {ok, url, status, title?, error?} | null, todos[{file, line, text}], leftovers[{file, count, errors[{line, code, message}]}], rewrite_stats {files, files_changed, lines, rewrites, todos}}`. With `build_fix`, `build` comes from the fix loop and adds `rounds`; otherwise a convert run with `build: true` builds `net10_targets`.
- Leftover build errors become work items `{kind: "build_fix", source: "build", estimate_days: min(3, 0.25 × errors), detail {file, errors[], codes[], run_id, branch}}`. Each convert run with `build_fix` replaces the open (`todo`) build items.

## Migration assistant (phase 4.1: request recorder)

- Run step `recorder` (runs after `rewrite`, before `build_fix`; steps always run in pipeline order). Adds `DevAtlas.Migration/ParityRecorder.cs`, `app.UseDevAtlasRecorder()` and `DevAtlas:Recorder` (Enabled false, Side new) to each .NET 10 web project, and creates `src.net10/DevAtlas.Recorder` (YARP 2.3.0, Side old). `run.net10.recorder = {proxy, old_url, web_projects[]}`.
- Recording line (JSON lines, `parity-recordings/recordings-<side>-<yyyyMMdd>.jsonl`): `{v: 1, id, side: old|new, at, method, path, query, status, duration_ms, endpoint, route_pattern, route {controller, action, ...} | null, request {headers, content_type, body}, response {headers, content_type, size, truncated, body}, error}`. Bodies only for text, JSON, XML and form content, up to MaxBodyBytes (65536); static file extensions are skipped.
- `GET /api/migration/plans/{id}/recorder` (signed in) → `{rules {mask_headers[], mask_fields[], mask_patterns[]}, defaults}`. `PUT` (maintainer) with the rules → same; 400 for an invalid regular expression. Plans include `recorder` (the rules).
- `POST /api/migration/plans/{id}/recordings {content, file_name?}` (maintainer, ≤ 50 MB) → `{imported, duplicates, skipped, problems[], rematched, sides {old, new}, summary}`. Lines are masked again with the plan's rules and matched to entry-point items (`matched_by: route_values | template | learned | null`); a line whose `id` is already stored is a duplicate. 400 when no line is a recording.
- `GET /api/migration/plans/{id}/recordings/summary` → `{total, entry_points, covered_both, recorded_any, unmatched {old, new}, entries[{entry_id, label, route, old, new, statuses {old {code: n}, new {...}}, last_at}]}`.
- `GET /api/migration/plans/{id}/recordings?entry_id=&side=old|new&unmatched=true&limit=100` → recordings without bodies. `GET /api/migration/recordings/{id}` → with `request` and `response`. `DELETE /api/migration/plans/{id}/recordings` (maintainer) → `{removed}`.
- Collection `parity_recordings`; plan counts gain `recordings`; deleting a plan removes them. Audit: `migration.recorder_rules`, `migration.recordings_import`, `migration.recordings_clear`.

## Migration assistant (phase 4.2: SQL capture)

- New-app recording lines gain `sql[{text, type: Text|StoredProcedure, params[] (names only), ms}]` (SqlClient diagnostics; `DevAtlas:Recorder:CaptureSql`, default true). String literals are `'?'`.
- Old-app SQL comes from the Extended Events export (`dotnet run -- xevents "<conn>"` in DevAtlas.Recorder): lines `{v: 1, kind: "sql", side: "old", at, text, type, object, duration_us, database, app}`, imported through the same `POST .../recordings` (response adds `sql_events`, `sql_linked`). Stored in `parity_sql`; each is linked to the old recording running at its time (start − 50 ms … start + duration + 250 ms, latest start first) and appended to that recording's `sql`.
- Recordings carry `sql[{text, type, params, ms, objects[]}]` and `sql_objects[]` (normalised names: brackets, database and `dbo.` dropped, lower case; temp tables, variables and `sys.` ignored).
- Summary entries gain `sql {expected (from the item's database surface), old, new, only_old, only_new, unexpected, not_seen}`; the summary adds `sql_events` and `sql_unlinked`.

## Migration assistant (phase 4.3: replay and compare)

- `GET/PUT /api/migration/plans/{id}/parity/settings` `{old_url, new_url, rules{compare_headers[], body_patterns[] (regex), ignore_json_paths[], threshold 50–100}}` → adds `defaults`, `allowed_hosts`. URLs must be http(s) on localhost/loopback or in `PARITY_ALLOWED_HOSTS` (400 otherwise). PUT is maintainer-only; audit `migration.parity_settings`.
- `POST /api/migration/plans/{id}/parity/replays` `{entry_ids?, include_unsafe=false, limit=200}` (maintainer) → replay `{id, status queued|running|succeeded|failed, mode live|recorded, old_url, new_url, requests, rules, started_at, started_by, progress{done,total}}`; 400 without a new URL or recordings, 409 while one runs. Distinct old recordings by method, path, query and body. Audit `migration.parity_replay`.
- Finished replays add `routes[{entry_id, label, route, wave, total, equal, score, green, failed_checks{status|headers|body|sql: n}}]`, `equal`, `total`, `score`, `green_routes`.
- `GET /api/migration/plans/{id}/parity/replays` (latest 50, without routes), `GET /api/migration/parity/replays/{id}`.
- `GET /api/migration/plans/{id}/parity?replay_id&route&failed&limit` and `GET /api/migration/parity/results/{id}`: `{route, recording_id, replay_id, request{method,path,query}, old, new (status, content_type, size, ms, error, key headers, masked body ≤ 60 KB), equal, checks{status, headers, body (null = not compared), sql?}, diffs[{check, detail, diff?}]}`.

## Migration assistant (phase 4.4: characterization tests)

- New run step `characterize` (after `recorder`, before `build_fix`; a .NET 10 step). The API passes the plan's old-app recordings (GET/HEAD/OPTIONS, matched to an entry point), entry points, parity rules and masking rules to the runner.
- Writes `src.net10/<Web>.Characterization/{<Web>.Characterization.csproj, CharacterizationTests.cs, characterization-rules.json, Snapshots/<entry>.json}` next to each .NET 10 web project (entries placed by project name). A case: `{name, entry, method, path, query, headers, body, bodyContentType, status, contentType, location, expected, compareBody}`; one per distinct request, at most 25 per entry; binary, truncated and HEAD responses compare status and headers only.
- The test project is added to `net10_targets` (built by build_fix, not run). Run results add `net10.characterization {projects[], cases, notes[]}`.

## Migration assistant (phase 4.5: strangler gateway)

- Run step `gateway` (after `characterize`): writes `src.net10/DevAtlas.Gateway/{DevAtlas.Gateway.csproj, Program.cs, appsettings.json (kept once edited), gateway-routes.json (the gateway's cache, kept)}`; run results add `net10.gateway {project, notes}`.
- `GET /api/migration/plans/{id}/gateway` → `{version, force_old, key_hint, key_created_at, last_poll, config_path, key_header, replay{id, at, score, threshold}|null, on_new, routes[{entry_id, label, route, wave, project, paths[], target old|new, switched_at, switched_by, parity{score, green, total}|null}]}`.
- Maintainer: `POST .../gateway/key` → `{key (shown once; only a SHA-256 is stored), header, config_path}`; `POST .../gateway/switch {entry_id, target, note?}` (to `new` only when the route is green in the latest succeeded replay, has a path, and the gateway is not rolled back: 400/409 otherwise); `POST .../gateway/rollback` (every route to old, `force_old`); `POST .../gateway/resume`. Each change increments `version`. Audit `migration.gateway_key|switch|rollback|resume`. Since 4.7 `switch` to `new` is refused (403): use requests.
- Gateway (no user session): `GET /api/migration/gateway-config/{plan_id}` with header `X-DevAtlas-Gateway-Key` → `{version, forceOld, routes[{id, label, paths[], methods[], target}]}`; 401 for an unknown plan or key, 403 when the Migration Assistant is off. Route states are stored under `gateway.routes.<sha1(entry_id)[:20]>` because entry ids contain dots.

## Migration assistant (phase 4.6: System.Web adapters)

- Run step `adapters` (after `recorder`). New app: `Microsoft.AspNetCore.SystemWebAdapters.CoreServices` 2.3.0; Program.cs gets `AddSystemWebAdapters().AddJsonSessionSerializer(...)`, then `AddRemoteAppClient(RemoteApp:Url, RemoteApp:ApiKey).AddSessionClient().AddAuthenticationClient(true)` when `RemoteApp:ApiKey` is set, otherwise `AddSession()` + `AddWrappedAspNetCoreSession()`; `UseSystemWebAdapters()` after routing/authorization; `.RequireSystemWebAdapterSession()` on MVC endpoint mappings.
- Old app (SDK-style or PackageReference only): `Microsoft.AspNetCore.SystemWebAdapters.FrameworkServices` 2.3.0, `GeneratedBindingRedirectsAction=Overwrite` (MSBuild.SDK.SystemWeb), `SystemWebAdapterConfiguration.AddSystemWebAdapters(this)…AddRemoteAppServer(RemoteAppApiKey).AddSessionServer().AddAuthenticationServer()` at the start of `Application_Start`, `SystemWebAdapterModule` and an empty `RemoteAppApiKey` in Web.config. Classic packages.config projects get a note instead.
- Run results add `net10.adapters {changed[], notes[]}`.
- Phase 2 change: the SDK-style step leaves `Microsoft.CodeDom.Providers.DotNetCompilerPlatform` and `Microsoft.Net.Compilers` to MSBuild.SDK.SystemWeb, moves Web.config `<system.codedom>` to version 3.6.0.0 and sets `GeneratedBindingRedirectsAction=Overwrite`.

## Migration assistant (phase 4.7: parity dashboard and two-person switching)

- Collection `gateway_requests {plan_id, entry_id, label, target: new, status: pending|approved|rejected|cancelled, note, parity, requested_by{id,name}, requested_at, decided_by?{id,name}, decided_at?, decision_note?}`.
- `POST /api/migration/plans/{id}/gateway/requests {entry_id, note?}` (maintainer): 400 unless the route is green, has a path and the gateway is not rolled back; 409 if it is already on new or has a pending request. Audit `migration.gateway_request`.
- `POST /api/migration/gateway/requests/{rid}/approve {note?}` (owner, not the requester): parity checked again (400), then the switch; audit `migration.gateway_approve` and `migration.gateway_switch` with `detail.requested_by`.
- `POST /api/migration/gateway/requests/{rid}/reject {note?}` (owner, or the requester to withdraw): status `rejected` or `cancelled`; audit `migration.gateway_reject`. Decided requests: 409.
- `POST .../gateway/switch {target: old}` stays one-step (maintainer) and cancels pending requests for the route.
- `GET .../gateway` rows add `history[]` (scores of the last 6 succeeded replays, oldest first) and `request` (pending or null); the view adds `pending[]` and `recent_decisions[]` (last 10).

## Migration assistant (phase 5.1: Web Forms markup model)

- `migration_assistant/webforms.py`: `parse_markup(text)` → `{directive, directive_attrs, registers[], imports[], tree[]}`; nodes `control {tag, prefix, name, id, attrs, line, children, html}`, `prop {name, attrs, children}` (property elements and templates), `text {text}`, `expr {kind: bind|out|encoded|expression|code, code}`. Server comments are dropped.
- `page_model(path, text, prefixes)` → `{kind: page|control|master, title, master, code_behind, inherits, controls[{id, type, name, category, container, template, line}], events[{control, type, event, handler}], bindings[{kind, code, fields[{fn, field, format}], container, template}], data_sources[], validators[], fields[], placeholders[], contents[], user_controls[], third_party[], unmapped[{type, count}], code_blocks, tree}`. `CONTROL_MAP` gives each asp control a category and its Razor Pages target.
- `read_site(project_dir)` resolves `master_path`, `master_chain` and user control paths; `notes` lists missing masters and content for placeholders the master lacks.
- Code map views of kind webform/user_control/master_page carry `webforms` (the `summary`). Readiness adds finding `webforms-unmapped` (high).

## Migration assistant (phase 5.2: Razor Pages skeletons)

- Run step `razor_pages` (after `scaffold`; needs the src.net10 copy). `net10.scaffold` now converts Web Forms apps (code-behind `*.aspx.cs|ascx.cs|master.cs|designer.cs|ashx.cs|asmx.cs` not copied; `program_web(..., pages=True, controllers=...)` adds `AddRazorPages`/`MapRazorPages`, and controllers only when the project has some).
- `migration_assistant/razor.py`: `add_razor_pages(base, projects)` → `(changed, notes, pages[{project, page, razor, route, handlers[], properties, todos}])`; `generate(project_dir, new_dir, root_ns, assembly)`; `translate_expr(code, in_item, members)` (None when unsafe); `handler_name(id, event)`; `cs_methods(cs)`.
- Files: `Pages/<folder>/<Name>.cshtml(.cs)` (`<Name>Model`, namespace `<Root>.Pages[.<Folder>]`), `Pages/Shared/_<Master>.cshtml`, `Pages/Shared/Components/<Uc>/Default.cshtml` + `ViewComponents/<Uc>ViewComponent.cs`, `Pages/_ViewImports.cshtml` (injects `IConfiguration Configuration`), `Pages/_ViewStart.cshtml` (most used master), `Pages/Error.cshtml` (`/error`). Program.cs gets `AddPageRoute("/Default", "")` per folder Default page. Projects with a SqlDataSource get Dapper 2.1.66, Microsoft.Data.SqlClient 6.1.6 and System.Security.Cryptography.Pkcs 10.0.15.
- Property names are the control id in PascalCase (`txtName` → `TxtName`, `+Visible`, `+Items`, `+Page`); `<%= ConfigurationManager.AppSettings["X"] %>` → `Configuration["AppSettings:X"]`.
- Run results add `net10.razor_pages {pages[], notes[]}`.

## Migration assistant (phase 5.3: code-behind translation)

- Run step `codebehind` (after `razor_pages`). `codebehind.translate_projects(base, projects, ai_cfg=None, builder=build)` → `(changed, notes, {projects[{project, build_ok, methods[{page, method, how: rules|stub|AI (<model>)}], errors[]}], translated, stubbed, ai, ai_usage})`; run results add `net10.codebehind` (same, plus `notes`, `ai`).
- `razor.generate(..., translate=True, overrides={page: {method: (how, body or "" for a stub)}})` writes translated models via `codebehind.page_model`; `razor.web_forms_projects` / `razor.write_project` are shared by both steps. Translate mode adds `[ViewState]` to display/list/grid/visibility properties, the `__DEVATLASSTATE` hidden field to each form, `@using DevAtlas.Migration`, `DevAtlas.Migration/WebForms.cs`, and in Program.cs `AddSingleton<DevAtlas.Migration.ApplicationState>()` plus `AddDistributedMemoryCache`/`AddSession`/`UseSession` when the code uses Session.
- Generated methods carry a marker line `// DevAtlas: <method> from <file> line N (rules|stub|AI (<model>))`; `codebehind.owner_of(text, line)` maps a compiler error to its method.
- `PUT /api/migration/plans/{id}/ai {enabled}`: owner only (403 otherwise), audited as `migration.plan_ai`. Plans return `ai_enabled`, `ai_enabled_by`; `GET /plans/{id}` and the PUT also return `ai_ready` (Admin AI on and the provider configured). A run passes AI to the step only when all three hold.
- `migration_assistant/ai.py`: `mask(code)`, `available(provider)`, `complete(cfg, system, prompt)` (anthropic SDK, Gemini REST, Ollama), `code_block(text)`.
- Test helper `tests/webapp.py`: `serve(csproj)` (runs the app on a free localhost port, yields an httpx client) and `form_fields(html)`.

## Migration assistant (phase 5.4: classic ASP translation)

- Run step `classic_asp` (after `codebehind`). Runs now include work items whose kind is `Classic ASP site` (path is the site folder); the .csproj steps skip them. `classic.translate_sites(base, projects, ai_cfg=None, builder=build)` → `(changed, notes, {sites: [{site, project, build_ok, todos, com[], pages[{page, route, razor, todos, stubs[], ai[]}], errors[]}], ai_usage})`; run results add `net10.classic_asp` (same plus `notes`, `ai`) and the new project joins `net10_targets`.
- `vbscript.py`: `statements(code, line)`, `structure(items)` (hoists Function/Sub/Class), `Translator(scope, drop, ids).run(body)` → C# lines with the statement id of each; `TranslateError` turns a statement into a TODO. `classic.read_items(rel, files)` inlines includes (`file=` relative to the page, `virtual=` to the site root).
- Generated: `<Site>.csproj` (Dapper 2.1.66, SqlClient 6.1.6, Pkcs 10.0.15), `Program.cs` (Razor Pages with `AddPageRoute` for default pages, session, `AspApplication`, `IAspGlobal`, COM registrations through `ComObjects`), `Pages/<path>.cshtml(.cs)` (`<Name>Model : AspPageModel`, `OnGet`/`OnPost` run `Main`), `GlobalAsa.cs`, `Com/I<ProgId>.cs`, `DevAtlas.Migration/ClassicAsp.cs` (source in `migration_assistant/runtime/`), `appsettings.json` (`DevAtlas:Ado:ConnectionString`), `wwwroot/`.
- Method markers: `// DevAtlas: <Main|Proc|Class.Proc> from <file> line N (rules|stub|AI (<model>))`. `AspPageModel` carries `[IgnoreAntiforgeryToken]` because the old forms have no token (TODO noted in the runtime).
- The plan AI switch (5.3) also covers this step.

## Migration assistant (phase 5.5: state mapping)

- Run step `state_map` (after `classic_asp`). `state_map.map_projects(base, projects)` → `(changed, notes, {rows, counts, review})`; writes `src.net10/STATE-MAP.md`. Run results add `net10.state_map` (rows capped at 300, plus `notes`).
- Row: `{app, scope: ViewState|Session|Application|Cache|TempData, key, target, review, why, kinds[], reads[], writes[], removes[] ("file:line"), at_start, pages[]}`. One row per (project folder, scope, key), and per page for ViewState. Session, Application and ViewState keys are case-insensitive; Cache keys are not.
- `scan_text(rel, text)` → accesses `{scope, key, file, line, access: read|write|remove, kind, method}`. In VBScript `x = y` counts as a write only at the start of a statement; clearing a key (null, Nothing, "") in Application_Start/Session_Start sets it, elsewhere it removes it.

## Migration assistant (phase 5.6: page parity)

- Parity rules add `webforms: "auto" | "on" | "off"` (auto: when the old body has `__VIEWSTATE`, `__DEVATLASSTATE` or `aspNetHidden`) and `visual_tolerance` (0–50, % of pixels, default 1). `GET /plans/{id}/parity/settings` adds `screenshots: "playwright" | "browser" | null`.
- `POST /plans/{id}/parity/replays` takes `screenshots: bool` (400 without an old URL or without a browser). Replays store `screenshots`. A result adds `webforms: bool`, and for drawn pages `checks.visual` (null when a capture failed), `visual: {changed_pct, box, size, error}`; `GET /parity/results/{id}` adds `screens: {old, new, diff}` as JPEG data URLs (collection `parity_screens`, removed with the plan).
- `parity.compare(...)` returns `webforms`; `parity.add_visual(res, visual, tolerance)`. `screens.capture(url, width, height)` → `(png, error)`; `screens.compare(old_png, new_png)` → `{changed_pct, box, size, old, new, diff}` (pixels whose colour moves by more than 40 count; pages padded with white to the same size; images stored scaled to 1000 px wide).

## Migration assistant (phase 6.1: WCF to CoreWCF)

- Run step `corewcf` (after `classic_asp`) for work items of kind `WCF service`; the scaffold step skips them. `corewcf.convert_services(base, projects, builder=build)` → `(changed, notes, {services: [{project, new_project, services[], endpoints[{service, address, binding, contract, supported, reason, port}], flags[], notes[], rewritten, metadata, build_ok, errors[]}]})`; run results add `net10.corewcf` and the new projects join `net10_targets`.
- Generated: `<Project>.csproj` (Sdk.Web, CoreWCF.Primitives/Http plus NetTcp, WebHttp, NetNamedPipe as needed, 1.9.2), `Program.cs` (`UseServiceModel` with `AddService`/`AddServiceEndpoint`/`AddServiceWebEndpoint`, a `Bindings` class with one method per binding configuration, metadata when `serviceMetadata` or a mex endpoint was there; with net.tcp, HTTP listeners and service base addresses come from `urls`), `appsettings.json` (plus `Urls` from self-hosted base addresses), `COREWCF.md`.
- `read_service_model(config)`, `read_svc(text)`, `read_types(sources)`, `binding_code(kind, cfg, cls, flags, where)`, `security_mode(kind, cfg)`, `rewrite_source(text)`.

## Migration assistant (phase 6.2: REST and gRPC for WCF and ASMX)

- Steps `rest_api` and `grpc_api` (after `corewcf`, both in NET10_STEPS). `service_api.add_apis(base, projects, kind, builder=build)` with kind `rest` or `grpc` → `(changed, notes, {projects: [{project, services[], operations, left_out[], build_ok, errors[], routes[{op, verb, route, compat?}], rpcs[]}]})`; run results add `net10.rest_api` / `net10.grpc_api`. Needs the project's `src.net10` copy (from `corewcf` or `scaffold`), else a note.
- REST writes `Api/<Service>Api.cs` (a `MapGroup("/api/<kebab>")`, request records, a fault filter, ASMX `[ScriptService]` compat routes) and registers the service class and `<Service>Api.Map(app)` in Program.cs. gRPC writes `Protos/<project_snake>.proto` (one per project: package `<project_snake>`, all services, shared messages, request/reply names prefixed with the service when op names collide), `Grpc/<Service>Rpc.cs`, `Grpc/ProtoMap.cs`, the `Grpc.AspNetCore` 2.85.0 package and one `<Protobuf GrpcServices="Server">` item. `.asmx.cs` is copied without System.Web.Services when missing. Re-running does not duplicate registrations.
- Both write `SERVICE-CLIENTS.md` (merged through `.devatlas-service-api.json`). Helpers: `read_services(sources)`, `read_data_types(sources)`, `proto_type(t, types)`, `mappable(op, types)`, `proto_file(services, types, csharp_ns, package)`, `rest_api_cs(svc, types, ns)`, `grpc_service_cs(...)`, `rewrite_asmx(text)`.

## Migration assistant (phase 6.3: Remoting and COM+)

- Step `remoting` (after `grpc_api`, in NET10_STEPS). `remoting.document_projects(base, projects, builder=build)` → `(changed, notes, {projects: [{project, skeleton, build_ok, errors[], components: [{type, tech: "Remoting"|"COM+", methods, callers, hosting[], complus[], left_out[]}]}]})`; run results add `net10.remoting`. A project with no `MarshalByRefObject` or `ServicedComponent` class is skipped; nothing at all gives `([], [], {projects: []})`.
- Writes `src.net10/REMOTING-COMPLUS.md` and, per server project with at least one mappable method, `src.net10/<AssemblyName>.Grpc/` (`<name>.csproj` with Grpc.AspNetCore, `Protos/<snake>.proto`, `Services/<Type>Rpc.cs` stubs throwing `Unimplemented`, `Program.cs`, `appsettings.json` with HTTP/2 and `Urls` on the old tcp, else http, channel port).
- Helpers: `read_hosting(files)` → `{servers[{type, uri, mode, file, line, from}], channels[{kind, port, file, line}], clients[{type, url, file, line, how}]}`; `find_components(code_index, hosting, dirs)`; `skeleton(name, comps, types, port)`; `report_md(projects)`. Callers come from the code map's `called_by`, merged across the class and the interface it implements, leaving out calls inside the type.

## Migration assistant (phase 6.4: reporting inventory)

- Step `reports` (after `remoting`, in NET10_STEPS). `reporting.inventory_projects(base, projects)` → `(changed, notes, {reports: [{file, kind: "RDLC"|"RDL"|"Crystal", target: "ssrs"|"rvcore"|"razor", target_label, why, size: "S"|"M"|"L", datasets[], used_by["file:line"], unused, error}]})`; writes only `src.net10/REPORTS.md`; run results add `net10.reports`.
- Helpers: `read_rdl(text)` (data_sources[{name, provider, connect (masked), shared}], datasets[{name, source, command_type, command, fields, query_parameters, object_type}], parameters, subreports, items, custom_code), `read_rpt(bytes)` (tables, fields, parameters, sql, subreports, groups, formulas: from the UTF-16 and ASCII text of the file), `find_usage(files)`, `recommend(report)`, `inventory(base, dirs)`, `report_md(reports)`.

## Migration assistant (phase 6.6: hardening)

- `runner.inside(base, rel) -> bool`: true only for a relative path that resolves under `base` (no absolute path, drive letter, UNC path or `..`). `apply_steps` drops work items whose `path` fails it and logs "Skipped work items whose path leaves the solution folder: …".
- `net10.scaffold_project` skips symbolic links; `runner._copy_snapshot` ignores them. `net10.scaffold` runs projects on up to 8 threads; results keep the input order.
- `remoting`: the `<Assembly>.Grpc` folder name is reduced to `[\w.-]` without leading dots.
- `ai.RISKY` `[(what, regex)]` and `ai.introduced_risk(original, code) -> what | None`: a risky API in the answer that the original did not use. `codebehind._ai_try` and `classic._ai` return None for such answers and add `"<page> <method>: the answer <what>, which the original code did not; left for a person."` to `ai_usage.rejected[]`; the step's notes show up to 10 as `AI answer not used: …`.
- Tests: `tests/test_hardening.py`, `tests/test_large_solution.py` (with `tests/synth.py`: `solution(projects, per_project)` → ingest files, `write(files, root)`).
- Docs: `docs/admin-guide.md`, `docs/security-review.md`.
