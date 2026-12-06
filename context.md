# DevAtlas — project context

## What this is
Internal .NET knowledge base ("DevAtlas") for a team maintaining two codebases:
a legacy .NET Framework 4.8 platform (IIS, Web Forms + MVC 5, WCF, ADO.NET/stored procedures)
and a modern .NET 8 platform (Clean Architecture, CQRS/MediatR, EF Core 8, minimal APIs).
Goal: a new hire can onboard without tribal knowledge.

## Stack
- Frontend: React + Vite + TS, Tailwind, shadcn/ui from `components/ui/`, lucide icons, react-router.
- Backend: `backend/server.py` (FastAPI, motor), `backend/seed_knowledge.py` (seed content).
- DB: MongoDB. Seeding runs on startup when collections are empty.
- Demo account: a local maintainer is seeded from `DEMO_EMAIL` / `DEMO_PASSWORD` in `backend/.env` (not committed).

## Routes
| Route | Access | Purpose |
|---|---|---|
| `/` | redirect | → `/dashboard` when signed in, else `/login` |
| `/login` | public | DevAtlas landing + sign in / sign up (hero + code card) |
| `/dashboard` | auth | Violet welcome card, projects grouped Legacy / Modern, new-project dialog |
| `/projects/:slug` | auth | Project hub: tabs (Overview / Architecture / Standards / Setup), doc list, onboarding card, stack |
| `/team` | auth | Owners and roles, who to ask before touching shared schema |
| `/standards` | auth | Tabs: coding standards (accordion) + validation rules summary (links to `/validation`) |
| `/validation` | auth | **Searchable validation repository**: 14 rules (shape 9 / policy 4 / invariant 1), filters by system/tier/severity, expand for legacy+modern implementation, add new rule |
| `/translations` | auth | **Legacy → modern pattern translator**: 12 curated patterns, search + category chips, side-by-side code, "what changes" steps and migration traps |
| `/snippets` | auth | **Bad vs standard trainer**: 18 interactive pairs, one per coding standard (CS-001…CS-018). Legacy-bad panel always visible with the reason list; modern standard hidden behind a per-card reveal (plus reveal-all), category/system filters, search, and a revealed-progress meter |
| `/feedback` | auth | **Standards feedback**: flag outdated standards or suggest improvements to architecture modules. Voting (per-user toggle), open/triaged/accepted/declined triage select, status + kind + target filters, search, counts, empty state. Dialog picks a real target from `/api/feedback/targets`; deep-linkable from the rulebook and article pages |
| `/contracts` | auth | **Data contracts registry**: 8 shared contracts (tables, views, HTTP, SOAP, event, file batch). Master-detail with kind/status filters, full-text field search, field table, compatibility rules, owner-vs-consumer code compare, breaking-change history, and the 5-rule change policy banner |
| `/deployments` | auth | **Deploy flows**: Legacy IIS vs container rollout runbooks. Modes: Legacy / Containers / Compare (default). 7 shared stages per flow with commands, checkpoints, warnings; per-flow cadence, duration, rollback window and downtime |
| `/glossary` | auth | Terms with split legacy/modern definitions |
| `/learning-path` | auth | 15-step onboarding with per-user progress |
| `/article/:slug` | auth | Doc reader with TOC scroll-spy, split compares, mark-read, edit |
| `/authoring` | auth | Create article / glossary term / standard |
| `/ingest` | auth | Import an existing .NET project folder: pick a folder, scan it, generate docs |

## Key components
- `components/shell/AppShell.tsx` — violet sidebar (collapsible 260↔56px, system groups with orange LEGACY / violet MODERN dots, pinned user block), 56px top bar with search field, dark status strip footer, optional `sidebar` + `toc` slots.
- `components/kb/Bits.tsx` — MicroLabel, SystemDot, FrameworkBadge, Pill, SystemTag, ProgressMeter, EmptyPanel, MetaRow, DottedRule.
- `components/kb/CodeBlock.tsx` (dark panel), `SplitCompare.tsx` (legacy vs modern signature), `BlockRenderer.tsx`, `Block.tsx`, `ArticleEditor.tsx`, `SearchDialog.tsx`.
- `lib/api.ts` (fetch + types), `lib/auth.tsx` (JWT context), `lib/markdown.ts` (md → blocks).

## Design
Locked by design_agent (violet DevAtlas SaaS): white surfaces, violet primary 263 70% 50%, accent lavender,
soft shadows, Inter throughout (mono for code only), orange dot = legacy, violet dot = modern.
See `design_guidelines.md`. Do not edit tokens; redesigns go through design_agent.

## Codebase import (feature added on request)
`/ingest` lets a signed-in engineer pick a real project folder (`webkitdirectory`). The browser reads text files only
(skips bin/obj/node_modules/.git/packages), posts `{path, content}` pairs to `POST /api/ingest`, and `backend/ingest.py`
(heuristics, no external deps) parses `.sln`/`.csproj` and greps sources for stack + risk signals.
Generated output: one `projects` doc per csproj (framework from `TargetFramework` *or* classic `TargetFrameworkVersion`,
system legacy|modern), two articles per project (architecture + setup) and one repo-wide scan article, all `origin: IMPORTED`
with `project: <name>` so the project hub lists them. Re-import is idempotent (upsert by slug).
Limits: 6000 files / 400 KB per file / ~7.5 MB total; larger folders get a clear inline message.

## Content (seeded, origin = SEED)5 projects (2 legacy: Atlas.Core, Billing.Integration · 3 modern: OrderPlatform.Api, OrderPlatform.Worker, Identity.Gateway),
6 team members, 15 articles (KB-0101…KB-0701), 35 glossary terms, 18 coding standards, 18 validation rules, 15 path steps.

## Deferred / known limits
- **Roles**: `maintainer`/`owner` can edit content; new signups are `engineer` (read + feedback + own progress). Promoted via the `users.role` field.
- Auth is email + password (SSO is copy-only, not implemented) — do not claim SSO works.
- No doc versioning; `updated` + `edited_by` are the only audit fields.
- Open items from the security review: self-signup is still open (no invite/domain allowlist), `DEMO_PASSWORD` is still seeded as a maintainer, no rate limiting, no length limits on models, unpinned dependencies.

## Guided project checklists (added this session)
- `GET /api/projects/{slug}/checklist` + `POST /api/projects/{slug}/checklist/step` (auth required).
- Content is generated in `backend/checklists.py` from the project record + its docs, so hand-created and imported projects both get a checklist; three fixed phases (architecture, standards, environment), three steps each.
- Steps are system-aware: legacy gets nuget/msbuild/iisexpress and shared-table framing; modern gets dotnet restore/build/run, user-secrets and endpoint/event framing.
- Completion stored per user in `checklist_progress` (one member never sees another's ticks).
- UI: `frontend/src/components/kb/ProjectChecklist.tsx` rendered in a new "Checklist" tab on `/projects/:slug`; the sidebar card now shows real per-project progress (it previously showed the global `/path` progress, which was wrong per project).
- The global `/learning-path` page still exists and is unchanged; it is the team-wide ramp, not the per-project checklist.

## GitHub import (added this session)
- `POST /api/ingest/github` `{repo, ref?, path?}` (maintainer only). `backend/github_repo.py` resolves the repo, lists the tree in one API call, fetches source text in parallel, then hands the files to the EXISTING `ingest_repository` handler — analysis and persistence are shared with the folder upload, no duplicated logic.
- Public repos need no credentials (tree via REST API, text via raw.githubusercontent.com which costs no rate limit). `GITHUB_TOKEN` in backend env switches to the contents API for private repos and 5,000 req/hour. Token never reaches the frontend.
- Reuses ingest limits (`is_candidate`, <=400 KB/file, <=300 files, <=14M chars) and sets `truncated` instead of failing.
- Errors mapped to 400/403/404/422/429/502 with actionable detail strings.
- UI: `/ingest` gained a source switcher ("Upload a folder" | "Read from GitHub"); result rendering extracted to `components/kb/IngestResult.tsx`, the GitHub form lives in `components/kb/GithubIngest.tsx`.

## Developer documentation
- `DEVELOPMENT.md` is the single guide for both sides: stack, repo layout, every backend module, the 51-endpoint API map, auth model, collections, frontend routes/components, design rules, feature recipes, env vars, debugging map, honest security gaps, and the not-yet-built roadmap. Keep it updated when routes, modules or features change.

## Local rebuild (2026-11-26)
Rebuilt from these specs as a standalone repo on a Windows laptop.
- MongoDB 7 runs from `docker-compose.yml` (container `devatlas-mongo`, volume `devatlas_mongo_data`, bound to 127.0.0.1:27017).
- Backend: `backend/server.py` + the modules listed in DEVELOPMENT.md, plus `md_blocks.py` (markdown subset <-> blocks, mirrored by `frontend/src/lib/markdown.ts`). 52 `/api` routes; 65 tests in `backend/tests/test_api.py`.
- Frontend: Vite dev server on 5173 proxies `/api` to uvicorn on 8000 (replaces the platform's Express proxy locally). 22 routes, 21 screens.
- Security gaps closed in this build: `JWT_SECRET`, `MONGO_URL`, `DB_NAME` and `CORS_ORIGINS` are required with no fallback; the demo maintainer is seeded only when `DEMO_EMAIL`/`DEMO_PASSWORD` are set; request models carry length limits; dependencies are pinned; `python-jose` is not used; CORS is an explicit origin list without credentials; `.env` is gitignored. Still open: self-signup is open, no rate limiting, 7-day tokens without revocation.
- Design: built on white surfaces per the guidelines body (the "Mode: DARK" note in the theme block contradicts the rest of the file and was not applied). The landing page says email and password sign-in, not SSO, because SSO is not implemented.
- Search covers the nine content collections; stored procedures are not searchable yet (they are static data reached through each legacy project's Stored procs tab).

## More import sources (2026-11-26)
`/ingest` now offers five sources: Folder, Zip file, GitHub, Bitbucket, Git URL. Backend in `backend/repo_sources.py`; endpoints `POST /api/ingest/archive|bitbucket|git` (maintainer only), all feeding the same `ingest_repository`. Git sources shallow-clone over https only with credentials from env (see `.env.example`), never prompting and never following symlinks. Framework detection reads `Directory.Build.props`. Verified live: ardalis/CleanArchitecture via Git URL (6 projects, .NET 11) and a public Bitbucket Cloud repo (cloned, correctly 422 as it has no .NET code). Tests: `backend/tests/test_sources.py`.

## Admin screen (2026-11-26)
Owner-only `/admin` (sidebar "Admin") with Users (change role, deactivate/reactivate), Invites (single-use links that set the role), Settings (sign-up mode open/domain/invite, allowed domains, session length, import sources) and Audit log (role, invite, settings and import events). Backend `admin_router` in `server.py`; new collections `settings`, `invites`, `audit`. Tokens carry a session version so role changes and deactivation sign the user out. First owner comes from `BOOTSTRAP_OWNERS`. The sign-in page reads `/api/auth/config` and shows an invite-code field when needed; `/login?invite=<code>` pre-fills it. Tests: `backend/tests/test_admin.py`.

## Ask the codebase (2026-11-29)
Signed-in chat at `/ask` (sidebar "Ask the codebase", plus "Ask about this code" on the Code map tab). `POST /api/projects/{slug}/ask` builds a `CodeGraph` (`backend/codeqa.py`) from `code_types`/`code_views`/articles, picks seed nodes from the question, walks callers/callees/views/table readers and writers, and packs the subgraph as numbered nodes. With `ANTHROPIC_API_KEY` and setting `ai_enabled`, Claude writes the answer and chain citing those nodes only; otherwise a code-map-only walk is returned. Code map members now carry `data_access` (SQL tables read/written, stored procs, EF DbSets). No source code is stored or sent. Tests: `backend/tests/test_codeqa.py`.
Providers (2026-12-01): `codeqa.ask_ai` routes to Claude (SDK), Gemini (REST generateContent, key in the x-goog-api-key header) or Ollama (`/api/chat` with a JSON schema). Owner settings `ai_provider`, `ai_model`, `ollama_url`, `allow_user_keys`. People can send their own Claude/Gemini key per request in `X-AI-Provider`/`X-AI-Key`/`X-AI-Model` headers; it is kept only in their browser and never stored or logged (`ai_usage.key_source` records "user").

## Dependency graph, step 1.3 (2026-12-02)
`backend/dependency_graph.py` `build_dependency_graph(files, readiness_projects)`: nodes per .csproj/.vbproj (id = normalised path, name = AssemblyName or file stem, readiness kind/framework/score/band/effort joined by path) plus `asp:<site>` nodes; edges from ProjectReference (resolved relative, else unique file name) and Reference whose name matches another project's assembly (`type: "assembly"`, evidence includes HintPath); .sln/.slnx membership. Tarjan SCCs (iterative) → cycles; layer = longest path to a leaf over the component graph; per node depends_on, used_by, dependents_total (self excluded), in_cycle, shared (used by 2+), blocked_by (Framework deps of a Framework project); edges flag cross_framework (modern → framework) and in_cycle. Runs in `build_code_index` after readiness → `code["deps"]`, stored in `code_meta.deps`, `GET /api/projects/{slug}/code/dependencies`, analyse result `code.deps`. UI `components/kb/DependencyGraph.tsx` in the readiness view (layered SVG up to 80 projects, order list always). Tests: `backend/tests/test_dependency_graph.py`.

## Readiness rules for old code, step 1.2 (2026-12-02)
`migration.py`: SOURCE_RULES add linq-to-sql, oracle-client, wse, asmx-client, enterprise-library (category Framework-only packages, shares its cap), thread-abort, typed-dataset. OLD_FRAMEWORKS maps net20..net461; a non-SDK csproj with the 2003 msbuild xmlns and no TargetFrameworkVersion is assumed net20. Findings `clr2` (high, 2 days + lines/10000, "hop to 4.8 first") and `old-4x` (low). `.dbml` files (now imported) add LINQ to SQL evidence with table counts; .aspx/.master with UpdatePanel/ScriptManager → `aspnet-ajax`. Classic ASP: `dynamic_nav` (Server.Execute/Transfer to a variable) → `asp-dynamic-nav`; unresolved includes → `asp-missing-includes`. Tests: `backend/tests/test_old_code_rules.py`.

## Classic ASP scanner, step 1.1 (2026-12-02)
`backend/classic_asp.py`: `parse_asp` (server code from `<% %>` and `<script runat=server>` at original lines, VBScript comments stripped; includes, Function/Sub/Property/Class, JScript functions, COM ProgIDs, SQL facts via code_index `_sql_facts`, ADO `CommandType=4` procs, Session/Application read/write, Request fields, links/forms/redirect/transfer/execute, login guards `If ... Session("X") ... Then ... Response.Redirect`, Windows auth server variables, dynamic Execute/Eval, SQL concatenated with Request, On Error Resume Next). `scan_classic_asp(files)` resolves includes (file= relative, virtual= site root, then suffix match), transitive includes, inherited guards, function calls across includes, sites (`site_roots`: global.asa folders, else top folder). `as_views` shapes files as code-map views (kinds `classic_asp`, `asp_include`, `global_asa`, extra `asp` dict). Wired into `build_code_index` (views + `out["asp"]`, `stats.asp_pages`), `build_db_surface(..., views)` (usages with `view` instead of member), `entry_points` (`classic_asp_page`), `migration._classic_asp_projects`, and `ingest.analyze_upload` (a project per site with framework "Classic ASP"). `.asp/.inc/.asa` are imported. Readiness wording now targets .NET 10. Tests: `backend/tests/test_classic_asp.py`.

## Migration assistant, phase 2: prepare on .NET Framework (2026-12-06)
`migration_assistant/convert.py`: `to_sdk_style` (web → MSBuild.SDK.SystemWeb/4.0.107 + MSBuild.Microsoft.VisualStudio.Web.targets 14.0.0.3 with `WebApplicationsTargetPath` when MSBuildRuntimeType is Core; WPF/WinForms → WindowsDesktop; packages.config → PackageReference + ReferenceAssemblies; keeps non-implicit and HintPath references; `<Compile Remove>` for .cs files not in the old project; GenerateAssemblyInfo false with Properties/AssemblyInfo.cs; custom targets kept except EnsureNuGetPackageBuildImports/MvcBuildViews), `retarget`, `retarget_config`, `retarget_packages_config`, `multitarget`. Microsoft.CSharp and System.Data.DataSetExtensions are NOT implicit in SDK-style net4x (found in the pilot). `runner.py`: `prepare` (worktree from HEAD when the source is in git, prefix = source relative to repo top; else a one-time snapshot repo `ws/<plan>/baseline` with `* -text`), `apply_steps` (`_read`/`_write` keep BOM and line endings byte for byte), `commit`, `build` (dotnet build of the .sln or each project, errors parsed; optional dotnet test), `patch`, `discard`, `remote_github`, `default_branch`, LIVE log. `api.py` run endpoints run the job with `asyncio.to_thread` in a background task (RUN_TASKS); stale runs → failed at startup. Analyzer `fix` command (`tools/DevAtlas.Analyzer/Fixes.cs`): rules httpcontext, appsettings, binaryformatter; generates `DevAtlas.Migration/HttpContextShim.cs` and `AppSettings.cs`. UI `components/kb/MigrationRuns.tsx` (run dialog, runs table, detail with summary/diff/log, patch, PR, discard with confirms). Local imports now store `code_meta.source.path`. Pilot: WebApplication1 (not in git → snapshot) sdk_style+retarget+code_fixes builds with `dotnet build` (0 code fixes needed). Tests: `backend/tests/test_migration_runs.py`.

## Migration assistant, phase 1 steps 1.4-1.9 (2026-12-06)
`migration_assistant/strategy.py` `recommend(readiness_project, dep_node)` → strategy in_place|strangler|rebuild|done, recipe (RECIPES by readiness kind), prerequisites (clr2 → 4.8 first, project-format → SDK-style, System.Web in a library), reasons, confidence. MVC/Web API in place when score ≥ 65 and ≤ 30k lines, else strangler; Web Forms and WCF strangler; classic ASP and Remoting/COM+/WF/WSE rebuild. `planner.py` `build(readiness, deps, entries, db_objects)` → strategies by project path, waves (0 = prep for non-SDK or prerequisites; then leaf-first by layer, not before dependencies, cycles together, WAVE_CAP_DAYS 20), items (project_prep, project_convert, entry_point for groups web_ui/http_api/service/background with ENTRY_DAYS estimates and detail: route, verbs, auth, file, line, touches from code_db usages). API: `POST /plans/{id}/generate {replace}` (409 without replace when generated items exist; replace deletes generated `todo` items, keeps started/manual; overrides kept; strategies stored with "." in keys replaced by U+FF0E), `PUT /plans/{id}/strategies {path, strategy, note}`, `GET /plans/{id}/export.csv`, `POST /plans/{id}/export/github {repo, labels, waves, statuses, limit}` (`export.py`, GITHUB_TOKEN, partial results on refusal, issue_url stored), `GET /plans/{id}/plan.pdf` (`report.build_plan_pdf`). UI: Migration assistant "Plan and waves" tab (strategy table with overrides, dependency graph, wave board, item dialog, add item, CSV/PDF/GitHub). entry_points: HttpApplication is no longer reported as an HTTP handler. Pilot: WebApp1 re-imported with Roslyn, plan generated (prep wave + wave 1, 5 items). Tests: `backend/tests/test_migration_plan.py`.

## Migration assistant, phase 0 (2026-12-02)
Package `backend/migration_assistant/` (no import of server.py: `build_router(Context(...))` receives get_db, auth deps, audit, settings, `_codebase_for`, `local_roots`, `roslyn.available`). `models.py`: collections `migration_plans`, `migration_items`, `transformation_runs`, `parity_results` (+ indexes via `ensure_indexes` at startup), Pydantic inputs, target `net10.0` only. `workspace.py`: read-only machine check (LOCAL_IMPORT_ROOTS, MIGRATION_WORKSPACE default `~/.devatlas/migrations`, git, .NET 10 SDK, analyzer). `api.py`: `/api/migration/status|portfolio|plans|plans/{id}|plans/{id}/items|items/{id}|plans/{id}/runs|plans/{id}/parity`; reads for signed-in users, writes for maintainers/owners, audited (`migration.*`); one open plan per codebase (409); setting `migration_assistant` (default on) gates everything except status. UI `frontend/src/pages/MigrationAssistant.tsx` at `/migration-assistant` (nav: Insight). Tests: `backend/tests/test_migration_assistant.py`. Next: phase 1 (classic ASP scanner, dependency graph, waves, work items from entry points, backlog export).

## .NET 8 readiness (2026-12-02)
`backend/migration.py` `build_readiness(types, views, files)` runs in `build_code_index` -> `code["migration"]` `{projects[], summary}`. Projects come from .csproj files (TFM from the project or the nearest Directory.*.props; SDK-style with none found = modern), packages from PackageReference/packages.config, non-System assembly references. Findings from SOURCE_RULES (regex over comment-stripped C#), Web Forms page/control counts, MVC/Web API controllers, .svc/[ServiceContract], PACKAGE_RULES grouped by severity, old-style csproj. Score: 100 - sum of per-category penalties (blocker 22 / high 10 / medium 5 / low 1.5 base, +log2(count) growth, per-category cap). Bands Ready 85+, Moderate 65+, Significant 40+, Rewrite-level. Effort days = max(1, lines/4000) + 2 + per-finding days (capped) -> S<=10, M<=30, L<=65, XL; range 0.7x-1.5x. Codebase score = LOC-weighted average of Framework projects. Stored in `code_meta.migration`; `GET /api/projects/{slug}/code/migration` and `/code/migration.pdf` (`report.build_readiness_pdf`); the analysis PDF gets a short section. UI `components/kb/MigrationReadiness.tsx` (tab ".NET 8 readiness" + report section). Tests: `backend/tests/test_migration.py`.

## Database surface (2026-12-02)
`backend/db_surface.py`: `parse_sql` (CREATE/ALTER TABLE/VIEW/PROC/FUNCTION/TRIGGER/TYPE with columns, PK/FK, params, reads/writes/execs via code_index `_sql_facts`, CTE names dropped), `parse_edmx` (regex, no XML parser: SSDL EntitySets/Functions, MSL set->table and FunctionImport->proc), `scan_member_sql` (per method source lines: ADO.NET/Dapper/SqlHelper/raw EF SQL; `const string` resolved; adds to `data_access` so Ask the codebase sees it), `build_db_surface` (DbContexts with DbSet->table via ToTable/[Table]/EDMX/convention, entity properties as columns minus navigations; usages; procs->tables). EF targets only link to known sets. Runs in `build_code_index` for both engines -> `code["db"]`. Stored in `code_db` + `code_meta.db_summary/db_contexts`; `GET /api/projects/{slug}/code/database`; UI `components/kb/DbSurface.tsx` (Database tab replaces Stored procs when the project has a codebase; report section). `.sqlproj`/`.edmx` are now imported; `.edmx`/`.sql` may be up to 3 MB (`ingest.max_file_bytes`). Tests: `backend/tests/test_db_surface.py`.

## Entry-point inventory (2026-12-02)
`backend/entry_points.py` `build_inventory(types, views, files, roslyn)` runs at the end of `build_code_index` (both engines) and returns `entries` + `entry_summary`. Kinds: webforms_page, page_method, asmx_operation, http_handler, mvc_action, webapi_action, razor_page, blazor_page, minimal_api, health_check, wcf_operation, signalr_hub, grpc_service, background_service, windows_service, hangfire_job, quartz_job, azure_function, webjob, program_main, global_asax, startup, http_module, middleware; grouped web_ui / http_api / service / background / startup. Auth resolution order: method attrs, class attrs, in-source base classes (and custom `*Attribute : AuthorizeAttribute`), global filters (FilterConfig / config.Filters / options.Filters), `RequireAuthorization` on Map* and groups, FallbackPolicy, Razor Pages conventions, web.config `<authorization>`/`<location>` (Web Forms only). Attributes now carry raw `text` (both parsers) and parameters carry attributes (Function triggers). Text scans strip comments first. Stored in collection `code_entries` and `code_meta.entry_summary`; `GET /api/projects/{slug}/code/entries`; UI `components/kb/EntryPoints.tsx` (project tab + analysis report). `.svc` files are now read on import. Tests: `backend/tests/test_entry_points.py`.

## Roslyn code model (2026-12-02)
`tools/DevAtlas.Analyzer` (C#, net8.0 with Roslyn 4.14 and net10.0 with Roslyn 5.12) opens a .sln/.slnx/.csproj/folder with MSBuildWorkspace and writes `devatlas.codemodel/1` JSON: projects (load mode, TFMs, packages, refs, compiler errors, namespaces used), types, members with resolved calls (doc-comment ids), object creations, EF DbSet access and SQL-like strings, DI registrations (MS DI, Autofac, Unity, Ninject, Simple Injector, Windsor, StructureMap) and entry points. Projects MSBuild can't load are parsed source-only in one shared compilation. `backend/roslyn.py` finds and runs it (net10 build preferred); `code_index.build_code_index(files, roslyn=model)` uses the model instead of tree-sitter for C# (views still parsed in Python), maps doc ids to member ids, fans interface calls out to DI-registered implementations first, and keeps external call names (`api`). Uploads and clones run `--source-only` (MSBuild can execute project code); full MSBuild only for `POST /api/analyze|ingest/local` under `LOCAL_IMPORT_ROOTS`. `code_meta.model` stores engine, projects, di, entry_points, warnings for the later features (entry-point inventory, DB usage, migration readiness, architecture rules). Tests: `backend/tests/test_roslyn.py` (real analyzer tests skip when it isn't built).

## Code map (2026-11-28)
Imports build a deep code map with a tree-sitter C# parser (`backend/code_index.py`): types, members, routes, call graph (resolved through fields, constructor-injected interfaces and their implementations), controller results (View/PartialView → .cshtml, RedirectToAction → action), layouts/_ViewStart/partials, Razor Pages, Web Forms markup (code-behind, control events, master pages, user controls, PageMethods) and JavaScript AJAX/fetch URLs matched to attribute or conventional routes. UI: "Code map" tab on the project page (`components/kb/CodeMap.tsx`) with search, layer filters, per-method callers/calls/front-end callers, view details and a Markdown deep-doc download. Checked against Microsoft's eShopOnWeb sample. Limitations: static analysis without a compiler (dynamic dispatch, reflection, DI registrations by convention and string-built URLs can be missed); VB.NET source is not parsed.
