# devatlas-analyzer

A small local .NET tool that reads a solution the way the compiler does (Roslyn, with MSBuild loading the projects) and writes a
**DevAtlas code model** (`devatlas.codemodel/1`, JSON). DevAtlas uses it in place of its built-in parser for types, members,
the call graph and DI registrations. Views (`.cshtml`, `.aspx`, JavaScript) are still read by DevAtlas itself.

It runs on your machine and never sends anything anywhere. The model holds names, signatures, file/line locations, resolved
calls and short SQL-looking strings. It never holds method bodies.

## Build

Needs the .NET 8 SDK or newer. It builds for both .NET 8 (Roslyn 4.14) and .NET 10 (Roslyn 5.x). DevAtlas uses the .NET 10 build
when that runtime is installed, because the newer Roslyn also loads projects for the newest Visual Studio / MSBuild.

```powershell
dotnet build -c Release tools/DevAtlas.Analyzer
```

## Run it by hand

```powershell
dotnet tools/DevAtlas.Analyzer/bin/Release/net10.0/devatlas-analyzer.dll C:\src\MyApp\MyApp.sln -o model.json
```

| Option | What it does |
|---|---|
| `<path>` | A `.sln`, `.slnx` or `.csproj`, or a folder. In a folder it uses the first solution it finds, otherwise every `.csproj`, otherwise every `.cs` file. |
| `-o file` | Where to write the model (default: stdout). |
| `--restore` | Run `dotnet restore` first, so calls into NuGet packages resolve. Downloads packages. |
| `--source-only` | Skip MSBuild: Roslyn parses and binds the `.cs` files in one compilation without project references or packages. |
| `--max-files N` | Stop after N source files (default 20000). |

## Code fixes (`fix`)

Used by the migration assistant on a migration branch. It edits files in place, so never point it at your working copy.

```powershell
dotnet tools/DevAtlas.Analyzer/bin/Release/net10.0/devatlas-analyzer.dll fix C:\work\branch --rules httpcontext,appsettings,binaryformatter -o report.json
```

| Rule | What it does |
|---|---|
| `httpcontext` | `HttpContext.Current` (reads) → `HttpContextShim.Current`; generates `DevAtlas.Migration/HttpContextShim.cs` per project. |
| `appsettings` | `ConfigurationManager.AppSettings["Key"]` → `AppSettings.Key`; generates a typed `DevAtlas.Migration/AppSettings.cs`. |
| `binaryformatter` | Adds a TODO above each `BinaryFormatter` use (it is gone in .NET 9+). |

It adds `using DevAtlas.Migration;`, adds `<Compile Include>` for generated files in old-style projects, and keeps each file's BOM and line endings.
The report lists `changes[{file, line, rule, before, after}]`, `generated`, `projects_updated` and `warnings`.

## How projects are loaded

1. **MSBuild** (default): every C# project in the solution, with its project references and (restored) packages.
   Calls are bound to the exact overload. Interface calls are linked to the implementation your DI container registers.
2. **Source-only fallback**: a project MSBuild can't load (for example a legacy .NET Framework project on a machine without its
   targeting pack) is parsed with Roslyn alone. In-solution calls still resolve; calls into missing assemblies show as framework calls.
   Each project in the model says which way it was loaded and how many compiler errors it had (`unresolved_type_errors` usually
   means packages weren't restored).

## Security

MSBuild evaluates project files, and a project file can run build logic. So DevAtlas only uses MSBuild on **local solutions
in folders the owner allows** (`LOCAL_IMPORT_ROOTS` in `backend/.env`). Uploaded folders, zips and cloned repositories are always
analysed with `--source-only`, which never runs any project code.

## What the model contains

- `projects`: name, path, SDK-style or legacy, target frameworks, output type, project references, NuGet packages (PackageReference
  and packages.config), assembly references, compiler error counts, and the namespaces used (for migration readiness).
- `types`: kind, full name, file/line, partial-class files, base types (in-source and all), attributes, modifiers, fields.
- `members`: methods, constructors, properties, fields, events and enum values with signatures, attributes, the interface member they
  implement and the method they override. Each body's `facts`: resolved calls (documentation-comment ids, also for framework calls),
  object creations, EF `DbSet` reads/writes, and SQL-looking strings.
- `di`: registrations for Microsoft.Extensions.DependencyInjection, Autofac, Unity, Ninject, Simple Injector, Castle Windsor and
  StructureMap/Lamar, with service, implementation, lifetime, file and line.
- `entry_points`: `Main`, top-level programs, `Startup`, `Global.asax`, hosted services, Azure Functions, WCF contracts, SignalR hubs,
  HTTP handlers/modules.

## Convert to ASP.NET Core (`convert`)

Used by the migration assistant on the `src.net10/` copy in a migration branch. It edits files in place.

```powershell
dotnet tools/DevAtlas.Analyzer/bin/Release/net10.0/devatlas-analyzer.dll convert C:\work\branch\src.net10 --rules mvc,webapi,config,httpcontext --api-route "api/{controller}/{id}" -o report.json
```

| Rule | What it does |
|---|---|
| `mvc` | `System.Web.Mvc` usings → `Microsoft.AspNetCore.Mvc`; `HttpNotFound`, `HttpStatusCodeResult`, `HttpPostedFileBase`, `Json(x, JsonRequestBehavior)`, `IsAjaxRequest`, `Request.QueryString`/`UserHostAddress`/`Cookies`; attributes `OutputCache`, `Bind(Include)`, `AcceptVerbs`, `ValidateInput`, `AllowHtml`, `ChildActionOnly`. |
| `webapi` | `ApiController` → `ControllerBase` with `[ApiController]` and `[Route]` from `--api-route`; verb attributes from method names; `IHttpActionResult`, `Request.CreateResponse`, `InternalServerError`, `FromUri`, `RoutePrefix`, `ResponseType`. |
| `config` | `ConfigurationManager.AppSettings[...]` / `ConnectionStrings[...]` → `AppConfig` (reads appsettings.json). |
| `httpcontext` | `HttpContext.Current` → `HttpContextShim.Current`. |

Where no safe rewrite exists (Session, `Server.MapPath`, `HttpResponseMessage`, `FormsAuthentication`, `BinaryFormatter` and so on) it inserts a `// TODO(DevAtlas):` line. The report lists `changes`, `todos`, `files`, `files_changed` and `lines`.
