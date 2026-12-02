using System.Xml.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.MSBuild;

namespace DevAtlas.Analyzer;

/// <summary>A compilation plus the source trees we report on, attributed to a project.</summary>
public sealed record Unit(string Project, Compilation Compilation, IReadOnlyList<SyntaxTree> Trees, Func<string, string>? ProjectOf = null);

public sealed class Loader(string input, bool sourceOnly, int maxFiles, Action<string> log)
{
    static readonly string[] SkipDirs = ["bin", "obj", "node_modules", ".git", ".vs", "packages", "TestResults", "wwwroot"];
    readonly string root = File.Exists(input) ? Path.GetDirectoryName(input)! : input;
    readonly CodeModel model = new();
    public bool Restore { get; init; }

    public string Rel(string path) => Path.GetRelativePath(root, path).Replace('\\', '/');

    public async Task<CodeModel> RunAsync()
    {
        model.Source.Name = Path.GetFileName(input.TrimEnd('\\', '/'));
        var solutions = new List<string>();
        var projects = new List<string>();
        if (File.Exists(input))
        {
            var ext = Path.GetExtension(input).ToLowerInvariant();
            if (ext is ".sln" or ".slnx") solutions.Add(input);
            else if (ext == ".csproj") projects.Add(input);
            else throw new ArgumentException("Give a .sln, .slnx or .csproj file, or a folder.");
            model.Source.Kind = ext.TrimStart('.');
        }
        else
        {
            solutions.AddRange(Find(root, "*.sln").Concat(Find(root, "*.slnx")).OrderBy(Depth).ThenBy(p => p));
            if (solutions.Count == 0) projects.AddRange(Find(root, "*.csproj").OrderBy(p => p));
            model.Source.Kind = solutions.Count > 0 ? Path.GetExtension(solutions[0]).TrimStart('.').ToLowerInvariant() : projects.Count > 0 ? "csproj" : "folder";
        }
        model.Source.Solutions = solutions.Select(Rel).ToList();

        var units = new List<Unit>();
        var covered = new HashSet<string>(StringComparer.OrdinalIgnoreCase);   // .cs files already in an MSBuild compilation
        var csprojs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var s in solutions) foreach (var p in ProjectsInSolution(s)) csprojs.Add(p);
        foreach (var p in projects) csprojs.Add(p);
        if (csprojs.Count == 0 && solutions.Count == 0) foreach (var p in Find(root, "*.csproj")) csprojs.Add(p);

        var loaded = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (!sourceOnly && (solutions.Count > 0 || csprojs.Count > 0))
        {
            try
            {
                await LoadWithMsBuild(solutions, csprojs.ToList(), units, covered, loaded);
            }
            catch (Exception ex)
            {
                model.Warnings.Add($"MSBuild could not be used ({ex.GetType().Name}: {ex.Message}). Falling back to source-only parsing.");
            }
        }

        // Projects MSBuild could not load (often legacy .NET Framework projects without their targeting packs or VS build tools),
        // and loose .cs files outside any loaded project, are parsed with Roslyn alone in one shared compilation.
        var leftovers = Find(root, "*.cs").Where(f => !covered.Contains(f)).ToList();
        if (leftovers.Count > 0)
        {
            var failedProjects = csprojs.Where(p => !loaded.Contains(p)).ToList();
            foreach (var p in failedProjects)
            {
                var info = ProjectFromXml(p);
                info.Load = "source-only";
                info.LoadNote ??= sourceOnly ? "Requested source-only parsing." : "MSBuild could not load this project; its .cs files were parsed with Roslyn without project references.";
                model.Projects.Add(info);
            }
            units.Add(SourceOnlyUnit(leftovers, units));
        }

        if (units.Sum(u => u.Trees.Count) > maxFiles) model.Warnings.Add($"Stopped after {maxFiles} source files.");
        var extractor = new Extractor(model, Rel, maxFiles);
        foreach (var u in units) extractor.Add(u);
        extractor.Finish();

        model.Stats.Projects = model.Projects.Count;
        model.Stats.ProjectsMsbuild = model.Projects.Count(p => p.Load == "msbuild");
        model.Stats.ProjectsSourceOnly = model.Projects.Count(p => p.Load == "source-only");
        return model;
    }

    async Task LoadWithMsBuild(List<string> solutions, List<string> csprojs, List<Unit> units, HashSet<string> covered, HashSet<string> loaded)
    {
        if (Restore)
            foreach (var target in solutions.Count > 0 ? solutions.Take(1) : csprojs)
                RunRestore(target);
        var props = new Dictionary<string, string>
        {
            ["Configuration"] = "Debug",
            ["DesignTimeBuild"] = "true",
            ["BuildProjectReferences"] = "false",
            ["RunAnalyzers"] = "false",
        };
        using var ws = MSBuildWorkspace.Create(props);
        ws.LoadMetadataForReferencedProjects = false;
        var failures = new List<string>();
#pragma warning disable CS0618 // the event is the only option on Roslyn 4.x, which still supports net8
        ws.WorkspaceFailed += (_, e) =>
        {
            if (e.Diagnostic.Kind == WorkspaceDiagnosticKind.Failure && failures.Count < 50) failures.Add(e.Diagnostic.Message);
        };
#pragma warning restore CS0618
        foreach (var s in solutions)
        {
            log($"Opening {Rel(s)} with MSBuild…");
            try { await ws.OpenSolutionAsync(s); break; }   // one solution workspace; extra solutions add their missing projects below
            catch (Exception ex) { model.Warnings.Add($"Could not open {Rel(s)}: {ex.Message}"); }
        }
        foreach (var p in csprojs)
        {
            if (ws.CurrentSolution.Projects.Any(x => string.Equals(x.FilePath, p, StringComparison.OrdinalIgnoreCase))) continue;
            try { log($"Opening {Rel(p)}…"); await ws.OpenProjectAsync(p); }
            catch (Exception ex) { failures.Add($"{Rel(p)}: {ex.Message}"); }
        }
        foreach (var f in failures.Distinct().Take(20)) model.Warnings.Add("MSBuild: " + Shorten(f));

        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var project in ws.CurrentSolution.Projects.Where(p => p.Language == LanguageNames.CSharp))
        {
            if (project.FilePath is null || !seen.Add(project.FilePath)) continue;   // multi-targeted projects appear once per framework
            var docs = project.Documents.Where(d => d.FilePath is not null && IsOwnSource(d.FilePath) && UnderRoot(d.FilePath)).ToList();   // not files NuGet packages add (e.g. the test SDK Program.cs)
            var onDisk = Find(Path.GetDirectoryName(project.FilePath)!, "*.cs").Count();
            if (docs.Count == 0 && onDisk > 0) continue;   // evaluation failed: leave it to the source-only pass
            var compilation = await project.GetCompilationAsync();
            if (compilation is null) continue;
            loaded.Add(project.FilePath);
            var trees = new List<SyntaxTree>();
            foreach (var d in docs)
            {
                var tree = await d.GetSyntaxTreeAsync();
                if (tree is null) continue;
                trees.Add(tree);
                covered.Add(d.FilePath!);
            }
            var info = ProjectFromXml(project.FilePath);
            info.Name = project.AssemblyName is { Length: > 0 } an ? an : info.Name;
            info.Load = "msbuild";
            info.Documents = trees.Count;
            info.OutputKind ??= project.CompilationOptions?.OutputKind.ToString();
            info.AssemblyReferences = project.MetadataReferences.OfType<PortableExecutableReference>()
                .Select(r => Path.GetFileNameWithoutExtension(r.FilePath ?? "")).Where(n => n.Length > 0 && !IsPlatformAssembly(n)).Distinct().OrderBy(n => n).Take(300).ToList();
            var diags = compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToList();
            info.Errors = diags.Count;
            info.UnresolvedTypeErrors = diags.Count(d => d.Id is "CS0246" or "CS0234");
            if (info.UnresolvedTypeErrors > 0)
                info.LoadNote = $"{info.UnresolvedTypeErrors} references to types that could not be found (restore packages or build once for full accuracy).";
            model.Projects.Add(info);
            units.Add(new Unit(info.Name, compilation, trees));
            log($"  {info.Name}: {trees.Count} files, {info.Errors} compiler errors");
        }
    }

    void RunRestore(string target)
    {
        log($"Restoring packages for {Rel(target)}…");
        try
        {
            var psi = new System.Diagnostics.ProcessStartInfo("dotnet", $"restore \"{target}\" --verbosity quiet")
                { RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false, CreateNoWindow = true };
            using var proc = System.Diagnostics.Process.Start(psi)!;
            var stdout = proc.StandardOutput.ReadToEndAsync();
            var stderr = proc.StandardError.ReadToEndAsync();
            if (!proc.WaitForExit(TimeSpan.FromMinutes(10))) { proc.Kill(true); model.Warnings.Add($"dotnet restore timed out for {Rel(target)}."); return; }
            if (proc.ExitCode != 0) model.Warnings.Add($"dotnet restore failed for {Rel(target)}: {Shorten((stdout.Result + stderr.Result).Trim())}");
        }
        catch (Exception ex) { model.Warnings.Add($"dotnet restore could not run: {ex.Message}"); }
    }

    Unit SourceOnlyUnit(List<string> files, List<Unit> loadedUnits)
    {
        log($"Parsing {files.Count} files with Roslyn (source-only)…");
        var parse = new CSharpParseOptions(LanguageVersion.Preview, preprocessorSymbols: ["DEBUG", "TRACE", "NETFRAMEWORK", "NET48"]);
        var trees = files.Take(maxFiles).Select(f => CSharpSyntaxTree.ParseText(File.ReadAllText(f), parse, f)).ToList();
        var refs = new List<MetadataReference>();
        var tpa = (AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") as string ?? "").Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries);
        refs.AddRange(tpa.Where(p => Path.GetFileName(p).StartsWith("System", StringComparison.OrdinalIgnoreCase) || Path.GetFileName(p) is "mscorlib.dll" or "netstandard.dll")
            .Select(p => MetadataReference.CreateFromFile(p)));
        refs.AddRange(loadedUnits.Select(u => u.Compilation.ToMetadataReference()));
        var compilation = CSharpCompilation.Create("SourceOnly", trees, refs,
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, nullableContextOptions: NullableContextOptions.Enable, allowUnsafe: true));
        var projectDirs = Find(root, "*.csproj").Select(p => (dir: Path.GetDirectoryName(p)! + Path.DirectorySeparatorChar, name: Path.GetFileNameWithoutExtension(p)))
            .OrderByDescending(x => x.dir.Length).ToList();
        string ProjectOf(string file) => projectDirs.FirstOrDefault(x => file.StartsWith(x.dir, StringComparison.OrdinalIgnoreCase)).name ?? "(no project)";
        if (!model.Projects.Any(p => p.Load == "source-only") && files.Count > 0)
            model.Projects.Add(new ProjectInfo { Name = "(source files)", Load = "source-only", LoadNote = "No project file; parsed with Roslyn without references.", Documents = trees.Count });
        foreach (var p in model.Projects.Where(p => p.Load == "source-only"))
            p.Documents = trees.Count(t => ProjectOf(t.FilePath) == p.Name);
        return new Unit("(source)", compilation, trees, ProjectOf);
    }

    ProjectInfo ProjectFromXml(string csproj)
    {
        var info = new ProjectInfo { Name = Path.GetFileNameWithoutExtension(csproj), Path = Rel(csproj) };
        try
        {
            var doc = XDocument.Load(csproj);
            var rootEl = doc.Root!;
            string? Prop(string name) => rootEl.Descendants().FirstOrDefault(e => e.Name.LocalName == name)?.Value.Trim();
            info.ProjectSdk = rootEl.Attribute("Sdk")?.Value ?? rootEl.Elements().FirstOrDefault(e => e.Name.LocalName == "Sdk")?.Attribute("Name")?.Value;
            info.SdkStyle = info.ProjectSdk is not null;
            var tfs = Prop("TargetFrameworks") ?? Prop("TargetFramework");
            if (tfs is not null) info.TargetFrameworks = tfs.Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).ToList();
            else if (Prop("TargetFrameworkVersion") is { } v) info.TargetFrameworks = ["net" + v.TrimStart('v').Replace(".", "")];
            info.OutputKind = Prop("OutputType");
            if (Prop("AssemblyName") is { Length: > 0 } asm) info.Name = asm;
            foreach (var e in rootEl.Descendants().Where(e => e.Name.LocalName == "PackageReference"))
                info.Packages.Add(new PackageRef(e.Attribute("Include")?.Value ?? e.Attribute("Update")?.Value ?? "?", e.Attribute("Version")?.Value ?? e.Elements().FirstOrDefault(x => x.Name.LocalName == "Version")?.Value, "PackageReference"));
            foreach (var e in rootEl.Descendants().Where(e => e.Name.LocalName == "ProjectReference"))
                info.ProjectReferences.Add(Path.GetFileNameWithoutExtension((e.Attribute("Include")?.Value ?? "").Replace('\\', '/')));
            foreach (var e in rootEl.Descendants().Where(e => e.Name.LocalName == "Reference"))
            {
                var name = (e.Attribute("Include")?.Value ?? "").Split(',')[0].Trim();
                if (name.Length > 0 && !IsPlatformAssembly(name)) info.AssemblyReferences.Add(name);
            }
            var pc = Path.Combine(Path.GetDirectoryName(csproj)!, "packages.config");
            if (File.Exists(pc))
                foreach (var e in XDocument.Load(pc).Descendants().Where(e => e.Name.LocalName == "package"))
                    info.Packages.Add(new PackageRef(e.Attribute("id")?.Value ?? "?", e.Attribute("version")?.Value, "packages.config"));
        }
        catch (Exception ex)
        {
            info.LoadNote = $"Could not read the project file: {ex.Message}";
        }
        return info;
    }

    IEnumerable<string> ProjectsInSolution(string sln)
    {
        var dir = Path.GetDirectoryName(sln)!;
        IEnumerable<string> paths;
        try
        {
            paths = sln.EndsWith(".slnx", StringComparison.OrdinalIgnoreCase)
                ? XDocument.Load(sln).Descendants().Where(e => e.Name.LocalName == "Project").Select(e => e.Attribute("Path")?.Value ?? "")
                : File.ReadLines(sln).Where(l => l.StartsWith("Project(")).Select(l => l.Split(',').ElementAtOrDefault(1)?.Trim().Trim('"') ?? "");
        }
        catch { yield break; }
        foreach (var p in paths)
            if (p.EndsWith(".csproj", StringComparison.OrdinalIgnoreCase))
            {
                var full = Path.GetFullPath(Path.Combine(dir, p.Replace('\\', Path.DirectorySeparatorChar)));
                if (File.Exists(full)) yield return full;
            }
    }

    static IEnumerable<string> Find(string dir, string pattern)
    {
        var stack = new Stack<string>();
        stack.Push(dir);
        while (stack.Count > 0)
        {
            var d = stack.Pop();
            string[] files = [], subs = [];
            try { files = Directory.GetFiles(d, pattern); subs = Directory.GetDirectories(d); } catch { }
            foreach (var f in files) yield return f;
            foreach (var s in subs)
                if (!SkipDirs.Contains(Path.GetFileName(s), StringComparer.OrdinalIgnoreCase)) stack.Push(s);
        }
    }

    static bool IsOwnSource(string path)
    {
        var parts = path.Replace('\\', '/').Split('/');
        return !parts.Any(p => p.Equals("obj", StringComparison.OrdinalIgnoreCase) || p.Equals("bin", StringComparison.OrdinalIgnoreCase));
    }

    bool UnderRoot(string path) => Path.GetFullPath(path).StartsWith(root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
    static int Depth(string p) => p.Count(c => c is '\\' or '/');
    static string Shorten(string s) => s.Length > 300 ? s[..300] + "…" : s;
    static bool IsPlatformAssembly(string n) =>
        n.StartsWith("System", StringComparison.OrdinalIgnoreCase) && !n.StartsWith("System.Web", StringComparison.OrdinalIgnoreCase)
            && !n.StartsWith("System.Data.Entity", StringComparison.OrdinalIgnoreCase) && !n.StartsWith("System.ServiceModel", StringComparison.OrdinalIgnoreCase)
        || n.StartsWith("Microsoft.Win32", StringComparison.OrdinalIgnoreCase) || n is "mscorlib" or "netstandard" or "Microsoft.CSharp" or "Microsoft.VisualBasic";
}
