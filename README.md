# DevAtlas

Internal knowledge base for a team that runs a legacy .NET Framework 4.8 codebase and a modern .NET 8 codebase, so a new hire can onboard without asking colleagues.

- **Backend:** FastAPI (Python) + Motor, in `backend/`. Every route is under `/api`.
- **Database:** MongoDB 7 in Docker (`docker-compose.yml`).
- **Frontend:** React 19 + TypeScript + Vite + Tailwind, in `frontend/`.

Specs: [`DEVELOPMENT.md`](DEVELOPMENT.md) (developer guide), [`contracts.md`](contracts.md) (API shapes, source of truth), [`context.md`](context.md) (build log), [`design_guidelines.md`](design_guidelines.md) (look and feel).

## Run it locally (Windows, PowerShell)

Prerequisites: Docker Desktop, Python 3.11+, Node 20+.

1. Start MongoDB (data persists in the `devatlas_mongo_data` volume):

   ```powershell
   docker compose up -d
   ```

2. Backend, first time only:

   ```powershell
   cd backend; python -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements.txt; Copy-Item .env.example .env
   ```

   Then edit `backend/.env` and set `JWT_SECRET` to a long random string. The demo logins below are already filled in.

3. Run the API on port 8000 (seeds the database on first start):

   ```powershell
   cd backend; .\.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000 --reload
   ```

4. Run the frontend on port 5173 (proxies `/api` to the backend):

   ```powershell
   cd frontend; npm install; npm run dev
   ```

5. Open http://localhost:5173 and sign in with one of the demo logins below.

## Roles and demo logins

DevAtlas has three roles. Everyone who signs up gets **engineer**; nobody can choose their own role.

| Role | Who it is for | What they can do |
|---|---|---|
| `engineer` | Everyone, including new hires | Read everything, search, tick their own learning path and project checklists, mark docs read, flag or suggest changes on Feedback, and vote |
| `maintainer` | Leads who own the content | Everything an engineer can do, plus: write and edit docs, add glossary terms, coding standards and validation rules, create projects, import codebases (folder, zip, GitHub, Bitbucket, Git URL), and triage feedback |
| `owner` | Admins (engineering managers) | Everything a maintainer can do, plus the **Admin** screen: change anyone's role, deactivate or reactivate users, create invite links, choose who can sign up, set how long sessions last, turn import sources on or off, and read the audit log |

The server enforces these rules: a maintainer-only call from an engineer gets a 403, even if the button is visible.

**Demo logins** (local development only):

| Role | Email | Password |
|---|---|---|
| maintainer (owner if listed in `BOOTSTRAP_OWNERS`) | `greta@gmail.com` | `Greta@1234` |
| engineer | `priya@devatlas.local` | `Priya@1234` |

They come from `DEMO_EMAIL` / `DEMO_PASSWORD` and `DEMO_ENGINEER_EMAIL` / `DEMO_ENGINEER_PASSWORD` in `backend/.env`. They are created the first time the API starts with those values set.

**The first owner (admin).** Put one or more emails in `BOOTSTRAP_OWNERS` in `backend/.env` and restart the API. While DevAtlas has no active owner, those accounts are promoted to owner at startup. To try the Admin screen with the demo login, set `BOOTSTRAP_OWNERS=greta@gmail.com`. After that, manage roles from **Admin** in the sidebar.

> **These passwords are public.** Before running DevAtlas anywhere other people can reach, blank those four variables in `backend/.env` and drop the demo users (command below).

Owners change roles on **Admin → Users**. Changing someone's role or deactivating them signs them out immediately. Owners can't change their own role, so there is always at least one owner.

To remove the demo users:

```powershell
docker exec devatlas-mongo mongosh devatlas --quiet --eval "db.users.deleteMany({origin:'SEED'})"
```

## Analysing a codebase

- **Small apps, no sign-in:** open http://localhost:5173/quick-analysis (also linked from the sign-in page). Pick a folder or zip (up to 400 source files / 4 MB, or a 5 MB zip), review what was found, press Analyse, and download the PDF report. Nothing is saved. Owners can switch this off in Admin → Settings.
- **Any size, signed in:** **Analyse codebase** in the sidebar. The analysis runs in memory first; download the PDF, discard it, or (maintainers and owners) press **Save to knowledge base** and confirm to store the projects, docs and code map.

### Compiler-accurate code map (Roslyn)

DevAtlas reads C# with the Roslyn compiler when the analyzer in `tools/DevAtlas.Analyzer` is built (needs the .NET 8+ SDK):

```powershell
dotnet build -c Release tools/DevAtlas.Analyzer
```

- **Local solution** (maintainers and owners): on **Analyse codebase**, pick **Local solution** and give the path of a `.sln`, `.slnx`, `.csproj` or folder on the machine running DevAtlas. It opens the solution with MSBuild like Visual Studio does: exact overloads, interface calls followed to the implementation your DI container registers, project references and packages, and a list of DI registrations and entry points. Tick "Restore NuGet packages first" if the solution hasn't been built on that machine. Only folders listed in `LOCAL_IMPORT_ROOTS` in `backend/.env` can be read (empty = off).
- **Uploads, zips and repositories** are read with Roslyn too, but source-only: MSBuild never runs on code someone sent, because project files can run build logic.
- Without the analyzer (or .NET), DevAtlas uses its built-in parser, as before. The Code map tab says which one read the code.

Source code never leaves the machine. See `tools/DevAtlas.Analyzer/README.md` for running it by hand and what the model contains.

### Entry points: where does a request come in?

Each imported codebase gets an **Entry points** tab (and a section in the analysis report) listing every way into the system, with the authorization the code puts on it:

- **Web pages:** Web Forms `.aspx` pages and their `[WebMethod]` page methods, MVC actions, Razor Pages handlers, Blazor `@page` components.
- **HTTP APIs:** Web API and ASP.NET Core API actions, minimal APIs (`MapGet`/`MapPost`/`MapGroup`), `.asmx` web methods, `.ashx` handlers, health checks.
- **Services:** WCF `[ServiceContract]` operations (with their `.svc` address), SignalR hub methods, gRPC services.
- **Background:** hosted services, Windows services, Hangfire and Quartz jobs, Azure Functions and WebJobs (trigger and schedule).
- **Startup and pipeline:** `Main` / top-level programs, Global.asax, Startup, HTTP modules, middleware.

Auth comes from the most specific place the code states it: the method, the class, a base controller, a global filter, `RequireAuthorization` / fallback policy, Razor Pages conventions, or `web.config` `<authorization>` rules. "No auth found" means none of those say anything, which is worth checking but may be intended or handled outside the code. MVC POST actions without `[ValidateAntiForgeryToken]` are flagged too. Codebases imported before this feature need a re-import to show the tab.

### Database surface

Each imported codebase gets a **Database** tab (and a section in the analysis report), extracted from the code instead of a hand-written list:

- **Schema:** `.sql` scripts and SQL Server Database Projects (`.sqlproj`): tables with columns, keys and foreign keys, views, procedures and functions with parameters, triggers, table types. EF6 `.edmx` models: store tables, mapped procedures and which context set maps to which table. `DbContext` classes (EF6 and EF Core): `DbSet<T>`, `[Table]`, `ToTable(...)`.
- **Code:** ADO.NET (`new SqlCommand(...)`, `CommandText`, `CommandType.StoredProcedure`, with constants resolved), Dapper `Query`/`Execute`, `SqlHelper.Execute*`, EF reads and writes, raw SQL (`SqlQuery`, `FromSqlRaw`, `ExecuteSqlRaw`) and EDMX function imports.
- **Links:** for every table and procedure, which methods read, write or call it, which procedures and views touch the table, and which procedures `EXEC` each other. Filters show procedures with no callers and objects the code uses but no script defines.

Projects that have a code map show **Database** in place of the old hand-written **Stored procs** tab (that list stays only for seeded demo projects without code). Re-import a codebase to fill it.

### .NET 10 readiness

Each imported codebase gets a **.NET 8 readiness** tab (and a section in the analysis report) with a **PDF for management**:

- **Per project:** framework, kind (Web Forms, MVC 5, Web API 2, WCF, Windows service, console, library), a **score from 0 to 100**, a **readiness band** (Ready, Moderate, Significant, Rewrite-level) and an **effort band** (S up to 2 weeks, M 2 to 6, L 6 to 13, XL more) with a day range.
- **Blockers with evidence:** System.Web (Web Forms pages, MVC 5, Web API 2, `HttpContext.Current`, session, modules and handlers, Global.asax, OWIN), WCF server hosting, .NET Remoting, AppDomain creation, BinaryFormatter and other unsafe formatters, Framework-only NuGet packages and control suites, plus COM+, Workflow Foundation, EF6, ConfigurationManager, registry and old-style project files. Each says what to do on .NET 8 and where it was found (file and line).
- **How it's calculated** is shown under the results and in the PDF: score = 100 minus capped penalties per blocker category; effort = a size base plus days per finding, as a 0.7x to 1.5x range. They are planning estimates, not quotes.

Older code gets its own rules: **.NET Framework 2.0/3.0/3.5** projects (including VS 2005 projects that name no version) are flagged to hop to 4.8 first, 4.0 to 4.6.1 to retarget, plus **LINQ to SQL** (`.dbml`, `DataContext`), `System.Data.OracleClient`, **WSE 2/3**, ASMX web references, Enterprise Library in code, **ASP.NET AJAX** (UpdatePanel/ScriptManager), `Thread.Abort`, typed DataSets, and for classic ASP computed `Server.Transfer`/`Execute` targets and include files missing from the import.

Projects already on .NET 5+ show as "Already modern".

Under the projects, **Dependencies and migration order** draws the project graph in layers: layer 0 depends on nothing in the code and moves first, each later layer only on earlier ones. It flags cycles (projects that must move together), references to a built DLL instead of the project, .NET 10 projects that still reference .NET Framework ones, and the most depended-on shared libraries. Click a project to highlight what it uses and what uses it. Re-import a codebase to fill the tab.

### Classic ASP sites

Imports now read classic ASP (`.asp`, `.inc`, `global.asa`). A site (a folder with `global.asa`, or the top folder of the `.asp` pages) becomes a project, and each file shows in the Code map with its VBScript Functions and Subs (and what they call), resolved `#include file`/`virtual` graph, COM objects (`Server.CreateObject`), SQL and ADO stored procedures, Session/Application keys, Request fields, links, forms, redirects and transfers, plus risks: SQL built from Request values, dynamic `Execute`/`Eval`, `On Error Resume Next`.

- **Entry points:** every `.asp` page, with its login guard (a `Session(...)` check that redirects, found in the page or any include) or Windows authentication; `global.asa` as start-up.
- **Database:** tables and procedures each page or include touches.
- **.NET 10 readiness:** the site is scored as a project: pages to rebuild, in-house COM components, built-in COM (ADO, FileSystemObject), SQL injection, dynamic script, Session, error handling.

### Migration assistant (phases 0 to 6)

**Migration assistant** in the sidebar (Insight) is where legacy codebases are planned onto **.NET 10**. Phase 0 delivers:

- **This machine:** whether the migration runner can work here: allowed source folders (`LOCAL_IMPORT_ROOTS`), a writable workspace for branches (`MIGRATION_WORKSPACE`, default `~/.devatlas/migrations`), git, the .NET 10 SDK and the Roslyn analyzer. Read-only.
- **Portfolio:** every mapped codebase with its readiness score, effort range, blockers and app kinds, and a **Create plan** button (maintainers and owners).
- **Plans and work items:** one open plan per codebase with a baseline (score, effort, blockers at creation), and work items by wave with status and estimates. Every change is in the audit log.
- Owners can switch it off in **Admin → Settings**.

**Plan and waves** (phase 1): press **Generate plan** and DevAtlas, from the latest import:

- picks a **strategy per project** (in place, strangler behind YARP, rebuild, or already modern) with the recipe, the share that can be automated, prerequisites (for example retarget 3.5 to 4.8 first) and the reasons. Maintainers can override it.
- orders the projects into **waves**: wave 0 prepares the .NET Framework projects without changing behaviour, then leaf-first waves of about 20 days each, never before a project they depend on, cycles together.
- creates **work items**: a preparation and a conversion item per project, and one per entry point (route, auth, file and line, database use) with an estimate.

The **wave board** tracks status per item; click one for its details, owner, actual days, pull request and notes. Export the backlog as **CSV**, as a **plan PDF**, or to a tracker, one issue or work item per item: **GitHub issues** (`GITHUB_TOKEN` with Issues: write), **Jira** Cloud or Data Center (`JIRA_URL` plus `JIRA_EMAIL` and `JIRA_API_TOKEN`, or a `JIRA_TOKEN` personal access token) or **Azure Boards** (`AZURE_DEVOPS_TOKEN` with Work Items: read & write; any work item type, optional area and iteration path). Items already exported to any of them are skipped. Regenerating keeps started and manual items, exported issue links and overrides.

**Prepare on .NET Framework** (phase 2), on the same tab: maintainers start a **run** on the solution folder (inside `LOCAL_IMPORT_ROOTS`) and pick steps:

- **SDK-style project files:** old `.csproj` files become SDK-style, still on .NET Framework. `packages.config` moves to `PackageReference`; web projects use `MSBuild.SDK.SystemWeb` (plus the web targets package, so `dotnet build` works without Visual Studio); `.cs` files the old project left out stay out.
- **Retarget to 4.8:** projects, `app.config`, `web.config` and `packages.config`.
- **Multi-target libraries:** class libraries with no System.Web, WCF or Windows-only code build for `net48;netstandard2.0`.
- **Roslyn code fixes:** `HttpContext.Current` to an injectable shim, `ConfigurationManager.AppSettings["x"]` to a typed `AppSettings` class, and a TODO on every `BinaryFormatter` use. Each fix adds a small shim so the code still builds on .NET Framework.

DevAtlas never edits your folder. In a git repository it adds a **worktree** on a new branch `migration/<codebase>/<id>` under `MIGRATION_WORKSPACE`; a folder that is not in git is copied once to a snapshot repository there. It commits the changes, runs `dotnet build` (and `dotnet test` if asked), and shows the summary, the diff and the live log. From a run you can **download the patch**, **open a draft pull request** (git repositories whose origin is on GitHub, Azure DevOps Repos, Bitbucket Cloud or Bitbucket Data Center; pushes the branch; needs that host's token: `GITHUB_TOKEN`, `AZURE_DEVOPS_TOKEN`, `BITBUCKET_TOKEN` or `BITBUCKET_USERNAME` with `BITBUCKET_APP_PASSWORD`, and `BITBUCKET_SERVER_URL` for Data Center; the token is checked before anything is pushed; linked work items move to In review) or **discard** it (removes the worktree and the local branch). Nothing is pushed until you choose Open pull request.

**Convert to .NET 10** (phase 3), in the same run dialog. These steps build a new .NET 10 project next to each old one, in `src.net10/` with the same folders, so both versions stay in the branch until the parity checks (phase 4) pass:

- **Create the .NET 10 projects:** an SDK-style `net10.0` project per old project. Web apps get a `Program.cs` written from Global.asax, RouteConfig, WebApiConfig, FilterConfig and the DI set-up (Unity, Autofac, Simple Injector, Ninject), with forms or Windows authentication and session; `web.config` becomes `appsettings.json` and transforms become `appsettings.{Environment}.json`. **Secrets are never copied:** passwords, keys and tokens become `SET-IN-USER-SECRETS-OR-ENVIRONMENT`. Views keep their paths, and `@Styles.Render`/`@Scripts.Render` bundles become `<link>`/`<script>` tags. Static files go to `wwwroot/`. Windows services become Worker Services (`AddWindowsService`) that run the existing `ServiceBase` class. Packages are mapped (MVC, Web API, Optimization and client libraries dropped, EF6 kept on 6.5, `System.Data.SqlClient` to `Microsoft.Data.SqlClient`). Web Forms projects get a Razor Pages `Program.cs` and leave their code-behind to the next step. Classic ASP sites and WCF services are converted by their own steps (below).
- **Web Forms to Razor Pages** (phase 5.2): every `.aspx` becomes a Razor Page at its old URL (`@page "/Contact.aspx"`; `Default.aspx` also answers `/`), master pages become layouts (the main placeholder is `@RenderBody()`, the others optional sections), user controls become view components (`<vc:cart>`). Form fields become `[BindProperty]` properties with DataAnnotations from the validators (Required, RegularExpression, Range with the right type, Compare, StringLength from MaxLength); buttons become `OnPost<Name>` handlers through `asp-page-handler`; `AutoPostBack` lists post to their change handler; GridView becomes a table with `?page` paging and row buttons, Repeater and ListView loops, DetailsView and FormView a single item; `Visible` toggles become `@if`; SqlDataSource becomes a Dapper helper method and ObjectDataSource a call to its select method. On its own this step leaves handlers and `Page_Load` as stubs carrying the old code as comments. What cannot be translated safely (third-party controls, unknown code in `<%= %>`) is a `TODO(DevAtlas)` comment, so the generated project builds.
- **Translate the code-behind** (phase 5.3, step `codebehind`): each code-behind method becomes a private method of its page model or view component, and `OnGet`/`OnPost<Name>` run them in Web Forms order (Page_Init, Page_Load, the handler, Page_PreRender). Rules translate controls to the generated properties (`txtName.Text` to `TxtName`, `pnl.Visible`, `ddl.SelectedValue`, `grid.DataSource` + `DataBind()` with paging, `DataKeys` to the row's key), `IsPostBack`, `ViewState`, `Session` (JSON in ASP.NET Core session) and `Application` through a small base class (`DevAtlas.Migration/WebForms.cs`), `Response.Redirect`, `Page.IsValid` to `ModelState.IsValid`, `Server.HtmlEncode`/`MapPath` and `Request.QueryString`. ViewState and the properties Web Forms kept in it travel in a hidden `__DEVATLASSTATE` field protected with ASP.NET Core data protection; a changed value is refused with 400, as Web Forms refused a ViewState that failed its MAC check. The project is then compiled; any method that does not build is put back as a stub with its old code and a TODO, until the build is clean. **AI is off by default**: an owner can switch it on for one codebase (Prepare and convert card), and then, if AI is also set up in Admin → Settings, the methods the rules could not do are sent one at a time, with connection strings and secret-looking values masked. AI code is kept only if it compiles (one retry with the compiler errors) and is marked `AI-generated by DevAtlas ... review before merging`.
- **Classic ASP to Razor Pages** (phase 5.4, step `classic_asp`): a classic ASP site becomes a .NET 10 project in `src.net10/<Site>/` with one Razor Page per `.asp` at its old URL (`default.asp` also answers its folder). The VBScript is translated to C# on a small runtime (`DevAtlas.Migration/ClassicAsp.cs`) that keeps VBScript's rules: variables are `dynamic` and operators, comparisons and conversions go through `VB.*` (Empty and Null, `+` on strings, banker's rounding, the built-in functions and constants); `Request`, `Response` (Write, Redirect and End stop the page as before), `Session`, `Application`, `Server` and `Err` work as the pages used them; `On Error Resume Next` keeps going with the error in `Err`; VBScript classes, `With`, `Select Case` and every loop form are translated. ADODB Connection, Recordset and Command run on Dapper and Microsoft.Data.SqlClient (OLE DB connection strings are converted, or set `DevAtlas:Ado:ConnectionString`); `Scripting.Dictionary` and the common `FileSystemObject` calls have equivalents; any other COM object becomes an interface and a stub under `Com/`, registered in Program.cs. Includes are inlined where they were included, as ASP did; `global.asa` becomes `GlobalAsa` (Application_OnStart on the first request, Session_OnStart per session); static files go to `wwwroot`. SQL built from request values is marked with a TODO. The project is compiled; a statement that does not build becomes a `TODO(DevAtlas)` comment and a procedure whose structure does not build becomes a stub carrying its VBScript. With AI switched on for the codebase, those procedures go to the AI (masked) and its code is kept only if it compiles.
- **WCF to CoreWCF** (phase 6.1, step `corewcf`): a WCF service project becomes a .NET 10 project on CoreWCF 1.9 in `src.net10/`, keeping its service contracts, data contracts and addresses (the `.svc` path for IIS-hosted services, the base address for self-hosted ones), so existing clients connect without changes; WSDL is still at `?wsdl`. Endpoints, bindings (size limits, timeouts, reader quotas, security mode, MTOM) and behaviours (metadata, exception details in faults) come from `<system.serviceModel>`, or WCF's default basicHttpBinding endpoint when there is none. basicHttp(s), wsHttp, netTcp (port from the address, overridable with `DevAtlas:NetTcpPort`), webHttp and netNamedPipe (Windows) are hosted; wsDualHttp, MSMQ, WS-Federation, WebSocket and custom bindings, and Message security (which CoreWCF cannot host), are left out with a TODO and listed in `COREWCF.md` for a decision, together with behaviours that are not carried over. `System.ServiceModel` namespaces become CoreWCF's, `[AspNetCompatibilityRequirements]` and the old ServiceHost code are removed.
- **REST or gRPC for services** (phase 6.2, steps `rest_api` and `grpc_api`): for WCF contracts and `.asmx` web services, a minimal API (`/api/<service>/<operation>`, GET for simple reads, POST with a JSON body otherwise; faults become 400 problem details) or one `.proto` per project with a gRPC service, both calling the existing service class, so the SOAP endpoints keep running beside them. ASP.NET AJAX callers of `/Name.asmx/Method` keep working (answered as `{"d": ...}`). Operations whose types have no proto form (dictionaries, DataSet, object) are left out of gRPC and listed. `SERVICE-CLIENTS.md` gives each operation's old SOAP action and its REST route and gRPC method, with notes for moving clients (svcutil, HttpClient, GrpcChannel and HTTP/2, decimals and dates on the wire). Run after the CoreWCF step (WCF) or the scaffold step (`.asmx` in a web app).
- **Remoting and COM+** (phase 6.3, step `remoting`): neither runs on .NET 10, so this step documents what has to be rebuilt and starts it. From the code map (built over the whole workspace, so callers in other projects count) it lists each remoted type (`MarshalByRefObject`) and serviced component (`ServicedComponent`): its public contract and the interface clients use, its hosting (channel, port, URI and mode, from code or `<system.runtime.remoting>`), its COM+ attributes (transactions, pooling, JIT activation, roles, queued components) with what replaces each on .NET 10, and every caller with file and line, plus client activation sites (`Activator.GetObject`, client config). All of it goes in `src.net10/REMOTING-COMPLUS.md`. Each server project also gets a gRPC host in `src.net10/<Assembly>.Grpc/`: a `.proto` from the contract (the 6.2 type mapping), a service class with a TODO stub per method naming the old method and line, and a Program.cs listening with HTTP/2 on the old channel's port. It builds; the method bodies are for a developer to port.
- **Reporting inventory** (phase 6.4, step `reports`): finds the `.rdlc`/`.rdl` (ReportViewer, Reporting Services) and Crystal Reports `.rpt` files and reads their data sources, datasets (stored procedure or query, fields, object data source), parameters, subreports, items and custom code; for Crystal files, the tables, fields, parameters and SQL found in the file. It finds what loads each one (ReportViewer and CrystalReportViewer controls with their ObjectDataSource, `LocalReport.ReportPath` with the `ReportDataSource` values, `ReportDocument.Load` with `SetDataSource`, typed `ReportClass` reports, subreports) and recommends a target with a reason and a size: Reporting Services for server reports, reports with their own query, and Crystal reports; the community ReportViewer port where the app feeds an .rdlc; a Razor page and a PDF library for small lists. Reports nothing loads are flagged. Nothing is converted; passwords in connection strings and `SetDatabaseLogon` are masked. The write-up is `src.net10/REPORTS.md`.
- **State map** (phase 5.5, step `state_map`): an inventory of every ViewState, Session, Application and Cache key in the chosen projects (C# code-behind, markup, Global.asax, classic ASP pages, includes and global.asa), with where it is written, read and removed, the kind of value (from casts and assignments) and what it becomes: ViewState the protected hidden field of 5.3; Session ASP.NET Core session, TempData when it is written, read once on one page and removed, or claims when it holds who the user is; Application configuration when only set at start-up, otherwise a singleton with locking; Cache `IMemoryCache`. Keys that need a person's decision are flagged for review: objects and collections in session or ViewState, Application changed by requests or sessions, identity in session, and keys read but never written. Written to `src.net10/STATE-MAP.md` and shown on the run.
- **Rewrite MVC and Web API code:** Roslyn rewrites namespaces, action results (`HttpNotFound`, `HttpStatusCodeResult`, `Json(..., AllowGet)`), `Request` APIs, attributes (`OutputCache`, `Bind(Include)`, `AcceptVerbs`, `FromUri`, `RoutePrefix`, `ResponseType`), `ApiController` to `ControllerBase` with `[ApiController]`, routes and verbs, `HttpContext.Current` and `ConfigurationManager`. Where no safe rewrite exists it leaves a `// TODO(DevAtlas):` comment.
- **Build, fix and try it:** builds the .NET 10 projects, applies rule fixes and builds again (up to 3 rounds). Errors left over become **Build fix** work items on the wave board, one per file. If it builds, DevAtlas starts the web app on a free local port and requests the home page. That shows the app starts, not that it behaves the same.

**Start from** lets a convert run build on the branch of an earlier run (for example the preparation run).

**Request recordings** (phase 4.1), on the same tab, collect real request and response pairs per entry point from both apps, for the parity checks later in phase 4:

1. Run the **Add the request recorder** step (with **Start from** set to your convert run). It adds recorder middleware to each .NET 10 web app, switched off, and creates `src.net10/DevAtlas.Recorder`, a small YARP proxy that forwards to the old app (its IIS Express URL from the old `.csproj`, or set `ReverseProxy:Clusters:old` in its `appsettings.json`).
2. In a test environment, start the old app and the recorder (`dotnet run` in `DevAtlas.Recorder`, listening on http://localhost:5080), and start the .NET 10 app with `DevAtlas__Recorder__Enabled=true`. Use both the same way.
3. Each writes `parity-recordings/recordings-<old|new>-<date>.jsonl` next to its project. Press **Import recordings** and pick the files.

DevAtlas matches each request to an entry point: by the controller and action the .NET 10 app routed to, by the entry point's route template, or for the old app by the path the new app served for the same entry point (so `/` finds the default route's action). The table shows per entry point how many requests each side recorded and their status codes; click a row for the masked requests and responses.

**Personal data is masked before anything is written**, and again on import. **Masking** sets the rules per plan: header names (Authorization, Cookie and Set-Cookie by default), field names in query strings, forms and JSON (a field is masked when its name contains an entry, so `password` also covers `ConfirmPassword`), and value patterns (e-mail addresses, card numbers). Run the recorder step again after changing them. Static files are not recorded and bodies stop at 64 KB. Record in test environments only.

**SQL capture** (phase 4.2) adds the SQL each request ran. The .NET 10 app records it itself (SqlClient diagnostics, so ADO.NET, Dapper, EF Core and EF6 on SQL Server). For the old app, the recorder step writes `DevAtlas.Recorder/sql/parity-xevents.sql`, an Extended Events session for the test SQL Server (database taken from `Web.config`); after recording, `dotnet run -- xevents "<connection string>"` in `DevAtlas.Recorder` exports it to `parity-recordings/sql-old-*.jsonl`, which you import like the other files. DevAtlas links each old-app statement to the request that was running at that moment. String literals become `'?'` and parameter values are never recorded. The table's **SQL** column shows, per entry point, tables and procedures used only by the old or only by the new app, ones missing from the code map's database surface, and code-map ones never seen.

**Replay and compare** (phase 4.3). In **Replay and compare → Settings**, give the old and the new app's URLs in the test environment (replays only go to this machine, or to hosts an admin lists in `PARITY_ALLOWED_HOSTS` in `backend/.env`). **Replay** sends each distinct recorded old-app request to both apps (GET, HEAD and OPTIONS unless you tick the box for others) and compares status, key headers, the body and the SQL each side used. HTML is compared as tags and text, so attribute order, whitespace, anti-forgery tokens, `?v=` bundle hashes and the case of local asset paths don't count; JSON is compared as data. GUIDs, timestamps and dates are ignored by default; add your app's own random or time-based values under *Values to ignore in bodies*. Leave the old URL empty to compare the new app with the recorded old responses instead. A route is green when at least 95% (configurable) of its requests give the same answer; click a route for each request's diff and both responses (masked like recordings).

**Web Forms and classic ASP page parity** (phase 5.6). When the old page is a Web Forms page (it has `__VIEWSTATE`; or set *Web Forms pages* to Always or Never), the framework's plumbing is left out on both sides before the HTML is compared: `__VIEWSTATE`, `__EVENTVALIDATION` and the other hidden fields (and the new app's `__DEVATLASSTATE` and anti-forgery token), `WebResource.axd`/`ScriptResource.axd` scripts and the `__doPostBack` script, generated ids (`ctl00_MainContent_txtName`), naming-container prefixes in names (`ctl00$MainContent$txtName` is compared as `txtname`), the form's action and postback handlers. Tick **Compare screenshots** to also draw each GET page that answers HTML in both apps and compare the pictures: the result shows the old page, the new page and the changes in red, and fails when more than the *screenshot tolerance* (1% of pixels by default) changed. Screenshots use Playwright when it is installed, otherwise Edge or Chrome already on the server in headless mode (or the browser at `PARITY_BROWSER`); nothing is downloaded. They need the old app's URL, go only to the allowed hosts, are capped at 40 pages a replay, and are stored with the results in MongoDB.

**Characterization tests** (phase 4.4). The run step *Generate characterization tests* writes `src.net10/<Web>.Characterization`, an xUnit project that starts the .NET 10 app in memory (`WebApplicationFactory<Program>`) and sends it every distinct GET recorded from the old app (up to 25 per entry point). The old app's masked answers are the expected results, one reviewable JSON file per entry point under `Snapshots/`, and they are compared like the replay: status, content type, Location, and the body as HTML tags and text or as JSON, with the plan's ignore patterns (`characterization-rules.json`). Run `dotnet test` there with whatever test configuration the pages need (database and so on); a failure shows where the new answer first differs. Run the step again after new recordings to refresh the snapshots.

**Strangler gateway** (phase 4.5). The run step *Create the strangler gateway* writes `src.net10/DevAtlas.Gateway`, a YARP gateway that goes in front of both apps. Each entry point becomes a route (its route template, plus paths DevAtlas learned from new-app recordings such as `/` for a default route); everything else goes to the old app. Set `DevAtlas:Gateway:OldUrl` and `NewUrl` per environment, create a key on the **Gateway** card and give it to the gateway as `DevAtlas__Gateway__Key`. The gateway reads its route table from DevAtlas every 15 seconds (`DevAtlas:Gateway:ConfigUrl`; set `DEVATLAS_PUBLIC_URL` in `backend/.env` so the generated URL is right) and keeps the last one in `gateway-routes.json`, so it keeps routing if DevAtlas is down. On the card, a route can move to the new app only while its latest replay is green, and only by two people (phase 4.7): a maintainer requests the switch, and an owner other than the requester approves it, after parity is checked again; **Roll back all** sends everything to the old app at the next poll, and `DevAtlas__Gateway__ForceOld=true` does the same on the gateway without DevAtlas. Responses carry `X-DevAtlas-Backend: old|new`; `GET /_devatlas/gateway` on the gateway machine shows the routes in force.

**Parity dashboard** (phase 4.7). The **Parity dashboard and gateway** card groups entry points by wave, with each wave's progress, every route's parity trend over the last six replays, and the switch requests waiting for an owner. Sending a route back to the old app needs only a maintainer and cancels any pending request. Every request, approval, rejection, withdrawal and switch is in the audit log with the note given, and the switch records both the requester and the approver.

**Shared session and sign-in** (phase 4.6). The run step *Share session and sign-in* adds the System.Web adapters 2.3.0 to both apps so a user keeps their session and sign-in when some pages come from the new app. In the .NET 10 app the adapters are always on; once `RemoteApp:Url` and `RemoteApp:ApiKey` are set, session and authentication come from the old app (otherwise it uses its own session). On the migration branch the old app gets the remote app server in `Global.asax.cs` and the adapter module in `Web.config`; this needs an SDK-style or PackageReference project (run *Convert to SDK-style* first, or install `Microsoft.AspNetCore.SystemWebAdapters.FrameworkServices` yourself). Session keys found in the old code (`Session["…"]`) are registered on both sides as strings: check their types. Set the same secret as `RemoteAppApiKey` (old app) and `RemoteApp:ApiKey` (new app) outside source control.

**Web Forms markup model** (phase 5.1). Every .aspx, .ascx and .master is read into a control tree: server controls, their property elements and templates (Columns, ItemTemplate...), data binding (`<%# Eval("X") %>`, `Bind`, `Item.X`), events (`OnClick="btnSave_Click"`), data sources with their commands and parameters, validators, form fields, master page placeholders and user controls (Register directives and web.config). The code map keeps a summary per page, and readiness reports controls the Razor Pages generator has no mapping for (third-party suites such as Telerik, Login, Wizard, Chart) with file and line.

The full plan (replay and compare, YARP cut-over) is in the project's Migration Assistant plan doc; later phases build on these records.

## Ask the codebase

Signed in, open **Ask the codebase** in the sidebar (or **Ask about this code** on a project's Code map tab) and ask in plain words, for example "What happens when a user submits the Contact form?" or "Where do we write to the Orders table?". The answer walks the chain from view to action, service, repository and table, and every step links to the method or view in the code map with its file and line.

- It answers from the saved code map and docs, so analyse and save a codebase first.
- Written answers come from an AI provider. An owner picks the server's provider in **Admin → Settings**: Claude (`ANTHROPIC_API_KEY`), Gemini (`GEMINI_API_KEY`) or a local Ollama model (no key; nothing leaves your network). Put the key in `backend/.env` and restart the API.
- **Your own key:** anyone can press the key button next to **Ask** and paste their own Claude or Gemini key. It stays in their browser (forgotten when the tab closes unless they tick "Remember"), is sent only with their questions, and is never saved on the server. Owners can turn this off.
- Without any key you still get the matching chain from the code map.
- Only names, signatures, file paths, line numbers, table names and short doc excerpts are sent to the AI, never source code. Each question is logged with its token use; 40 questions per person per hour.

## Importing a codebase

Maintainers can open **Import codebase** and pick a folder, upload a `.zip`, or read from GitHub, Bitbucket Cloud or any https Git URL (GitLab, Azure DevOps, Bitbucket Server). Public repositories need nothing; for private ones set the matching token in `backend/.env` (see `.env.example`) and restart the API. The Git options need `git` installed on the machine running the API.

## Running DevAtlas for a team

- [Admin guide](docs/admin-guide.md): install, every `backend/.env` setting, roles, the AI switch, integration tokens and their scopes, large solutions (antivirus exclusions, Dev Drive), backups and troubleshooting.
- [Security review](docs/security-review.md) of the migration runner and AI paths (phase 6.6): what was fixed, the controls in place and the risks that remain.

Large solutions (phase 6.6): a 5,000-file, 52-project solution imports in about 15 seconds, its code map pages and plan generation answer in under a second, and scaffolding its .NET 10 projects takes about 13 seconds. The runner skips work items whose path leaves the solution folder, never follows symbolic links, and does not use an AI answer that brings in a risky API (processes, file deletion, network, native code and so on) the original code did not use; the run lists those as "AI answer not used".

## Tests and checks

```powershell
cd backend; .\.venv\Scripts\python -m pytest -q tests
```

```powershell
cd frontend; npm run typecheck
```

Backend tests use a throwaway `<DB_NAME>_test` database on the same MongoDB.

## Reset the seeded content

Seeding only fills empty collections. To start over, drop the database and restart the API:

```powershell
docker exec devatlas-mongo mongosh devatlas --quiet --eval "db.dropDatabase()"
```
