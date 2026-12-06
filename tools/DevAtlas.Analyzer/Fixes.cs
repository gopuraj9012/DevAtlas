using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace DevAtlas.Analyzer;

/// <summary>
/// `devatlas-analyzer fix &lt;folder&gt; --rules httpcontext,appsettings,binaryformatter -o report.json`
/// Mechanical code changes that keep behaviour on .NET Framework and make the later move to .NET 10 smaller:
///   httpcontext      HttpContext.Current -> HttpContextShim.Current (one swappable place; a shim file is added per project)
///   appsettings      ConfigurationManager.AppSettings["Key"] -> AppSettings.Key (a typed settings class per project)
///   binaryformatter  a TODO comment on each BinaryFormatter use (replacing it automatically is not safe)
/// Works on syntax only (no build needed), keeps each file's encoding and line endings, and edits files in place:
/// run it on a migration branch, never on a working copy.
/// </summary>
public static class Fixes
{
    const string Ns = "DevAtlas.Migration";
    static readonly string[] SkipDirs = ["bin", "obj", "packages", ".git", ".vs", "node_modules"];

    public sealed record Change(string File, int Line, string Rule, string Before, string After);
    public sealed class Report
    {
        public List<Change> Changes { get; set; } = new();
        public List<string> Generated { get; set; } = new();
        public List<string> ProjectsUpdated { get; set; } = new();
        public List<string> Warnings { get; set; } = new();
    }

    public static int Run(string[] args)
    {
        string? folder = null, output = null;
        var rules = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "httpcontext", "appsettings", "binaryformatter" };
        for (int i = 1; i < args.Length; i++)
        {
            if (args[i] is "--rules" && i + 1 < args.Length) rules = new HashSet<string>(args[++i].Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries), StringComparer.OrdinalIgnoreCase);
            else if (args[i] is "-o" or "--out" && i + 1 < args.Length) output = args[++i];
            else if (folder is null && !args[i].StartsWith('-')) folder = args[i];
        }
        if (folder is null || !Directory.Exists(folder)) { Console.Error.WriteLine("Usage: devatlas-analyzer fix <folder> [--rules httpcontext,appsettings,binaryformatter] [-o report.json]"); return 2; }
        var report = Apply(Path.GetFullPath(folder), rules);
        var json = JsonSerializer.Serialize(report, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = false });
        if (output is null) Console.Out.Write(json); else File.WriteAllText(output, json);
        return 0;
    }

    public static Report Apply(string root, ISet<string> rules)
    {
        var report = new Report();
        var settingsByProject = new Dictionary<string, SortedDictionary<string, string>>(StringComparer.OrdinalIgnoreCase);   // project dir -> member -> key
        var shimProjects = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var file in Find(root, "*.cs"))
        {
            if (Path.GetFileName(Path.GetDirectoryName(file)!) == Ns) continue;   // our own generated files
            var bytes = File.ReadAllBytes(file);
            var bom = bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF;
            var text = Encoding.UTF8.GetString(bytes, bom ? 3 : 0, bytes.Length - (bom ? 3 : 0));
            var nl = text.Contains("\r\n") ? "\r\n" : "\n";
            var tree = CSharpSyntaxTree.ParseText(text, new CSharpParseOptions(LanguageVersion.Preview), file);
            var rootNode = tree.GetCompilationUnitRoot();
            var rel = Path.GetRelativePath(root, file).Replace('\\', '/');
            var project = ProjectDirOf(file, root);
            var replacements = new Dictionary<SyntaxNode, SyntaxNode>();
            var needsUsing = false;

            if (rules.Contains("httpcontext") && project is not null)
            {
                foreach (var ma in rootNode.DescendantNodes().OfType<MemberAccessExpressionSyntax>())
                {
                    var ex = ma.Expression.ToString();
                    if (ma.Name.Identifier.Text != "Current" || ex is not ("HttpContext" or "System.Web.HttpContext")) continue;
                    if (ma.Parent is AssignmentExpressionSyntax a && a.Left == ma) continue;   // tests that set HttpContext.Current keep doing so
                    var repl = SyntaxFactory.ParseExpression("HttpContextShim.Current").WithTriviaFrom(ma);
                    replacements[ma] = repl;
                    report.Changes.Add(new Change(rel, Line(ma), "httpcontext", ma.ToString(), "HttpContextShim.Current"));
                    shimProjects.Add(project);
                    needsUsing = true;
                }
            }
            if (rules.Contains("appsettings") && project is not null)
            {
                foreach (var ea in rootNode.DescendantNodes().OfType<ElementAccessExpressionSyntax>())
                {
                    if (!Regex.IsMatch(ea.Expression.ToString(), @"^(System\.Configuration\.|System\.Web\.Configuration\.)?(ConfigurationManager|WebConfigurationManager)\.AppSettings$")) continue;
                    if (ea.ArgumentList.Arguments.Count != 1 || ea.ArgumentList.Arguments[0].Expression is not LiteralExpressionSyntax { RawKind: (int)SyntaxKind.StringLiteralExpression } lit) continue;
                    if (ea.Parent is AssignmentExpressionSyntax a && a.Left == ea) continue;
                    var key = lit.Token.ValueText;
                    var map = settingsByProject.TryGetValue(project, out var m) ? m : settingsByProject[project] = new();
                    var member = map.FirstOrDefault(kv => kv.Value == key).Key ?? Unique(Identifier(key), map);
                    map[member] = key;
                    replacements[ea] = SyntaxFactory.ParseExpression($"AppSettings.{member}").WithTriviaFrom(ea);
                    report.Changes.Add(new Change(rel, Line(ea), "appsettings", ea.ToString(), $"AppSettings.{member}"));
                    needsUsing = true;
                }
            }
            var newRoot = replacements.Count > 0 ? rootNode.ReplaceNodes(replacements.Keys, (orig, _) => replacements[orig]) : rootNode;
            var newText = newRoot.ToFullString();
            if (rules.Contains("binaryformatter"))
            {
                var lines = newText.Split('\n').ToList();
                var reparsed = CSharpSyntaxTree.ParseText(newText).GetCompilationUnitRoot();
                var targets = reparsed.DescendantNodes().OfType<ObjectCreationExpressionSyntax>()
                    .Where(o => o.Type.ToString().EndsWith("BinaryFormatter", StringComparison.Ordinal))
                    .Select(o => o.FirstAncestorOrSelf<StatementSyntax>() as SyntaxNode ?? o.FirstAncestorOrSelf<MemberDeclarationSyntax>())
                    .Where(s => s is not null).Select(s => s!.GetLocation().GetLineSpan().StartLinePosition.Line).Distinct().OrderByDescending(l => l).ToList();
                foreach (var l in targets)
                {
                    if (l > 0 && lines[l - 1].Contains("TODO(DevAtlas): BinaryFormatter")) continue;
                    var indent = Regex.Match(lines[l], @"^\s*").Value;
                    lines.Insert(l, indent + "// TODO(DevAtlas): BinaryFormatter is removed in .NET 9 and later; replace it with System.Text.Json or DataContractSerializer." + (nl == "\r\n" ? "\r" : ""));
                    report.Changes.Add(new Change(rel, l + 1, "binaryformatter", "new BinaryFormatter()", "TODO comment added"));
                }
                newText = string.Join('\n', lines);
            }
            if (needsUsing && !Regex.IsMatch(newText, @"^\s*using\s+DevAtlas\.Migration\s*;", RegexOptions.Multiline))
                newText = AddUsing(newText, nl);
            if (newText != text)
            {
                var outBytes = Encoding.UTF8.GetBytes(newText);
                File.WriteAllBytes(file, bom ? [0xEF, 0xBB, 0xBF, .. outBytes] : outBytes);
            }
        }
        foreach (var project in shimProjects)
            Generate(root, project, "HttpContextShim.cs", ShimSource(), report);
        foreach (var (project, map) in settingsByProject)
            Generate(root, project, "AppSettings.cs", SettingsSource(map), report);
        return report;
    }

    static void Generate(string root, string projectDir, string name, string source, Report report)
    {
        var dir = Path.Combine(projectDir, Ns);
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, name);
        File.WriteAllText(path, source.Replace("\n", "\r\n"), new UTF8Encoding(true));
        report.Generated.Add(Path.GetRelativePath(root, path).Replace('\\', '/'));
        // old-style projects list their files: add ours
        var csproj = Directory.GetFiles(projectDir, "*.csproj").FirstOrDefault();
        if (csproj is null) return;
        var xml = File.ReadAllText(csproj);
        if (Regex.IsMatch(xml, @"<Project\b[^>]*\bSdk\s*=")) return;
        var include = $"{Ns}\\{name}";
        if (xml.Contains(include, StringComparison.OrdinalIgnoreCase)) return;
        var m = Regex.Match(xml, @"(\s*)<Compile Include=");
        xml = m.Success ? xml.Insert(m.Index, $"{m.Groups[1].Value}<Compile Include=\"{include}\" />") : xml.Replace("</Project>", $"  <ItemGroup>\r\n    <Compile Include=\"{include}\" />\r\n  </ItemGroup>\r\n</Project>");
        File.WriteAllText(csproj, xml);
        var rel = Path.GetRelativePath(root, csproj).Replace('\\', '/');
        if (!report.ProjectsUpdated.Contains(rel)) report.ProjectsUpdated.Add(rel);
    }

    static string ShimSource() => """
        // Added by DevAtlas Migration Assistant. One place to read the current HttpContext, so code no longer reaches for the
        // static HttpContext.Current directly: tests can swap the provider, and on ASP.NET Core it can wrap IHttpContextAccessor.
        namespace DevAtlas.Migration
        {
            public interface IHttpContextProvider
            {
                System.Web.HttpContext Current { get; }
            }

            public static class HttpContextShim
            {
                public static IHttpContextProvider Provider { get; set; } = new SystemWebProvider();

                public static System.Web.HttpContext Current => Provider.Current;

                private sealed class SystemWebProvider : IHttpContextProvider
                {
                    public System.Web.HttpContext Current => System.Web.HttpContext.Current;
                }
            }
        }

        """;

    static string SettingsSource(SortedDictionary<string, string> map)
    {
        var sb = new StringBuilder();
        sb.Append("""
            // Added by DevAtlas Migration Assistant. Every appSettings key this project reads, in one typed class. On .NET 10 the
            // same properties can read IConfiguration / IOptions instead of ConfigurationManager, and callers stay unchanged.
            namespace DevAtlas.Migration
            {
                public static class AppSettings
                {

            """);
        foreach (var (member, key) in map)
            sb.Append($"        public static string {member} => System.Configuration.ConfigurationManager.AppSettings[\"{key.Replace("\"", "\\\"")}\"];\n");
        sb.Append("    }\n}\n");
        return sb.ToString();
    }

    static string AddUsing(string text, string nl)
    {
        var usings = Regex.Matches(text, @"^\s*using\s+[\w.]+\s*;[^\S\n]*\r?$", RegexOptions.Multiline);
        if (usings.Count > 0)
        {
            var last = usings[^1];
            var end = text.IndexOf('\n', last.Index + last.Length - 1);
            end = end < 0 ? text.Length : end + 1;
            return text.Insert(end, $"using {Ns};{nl}");
        }
        return $"using {Ns};{nl}" + text;
    }

    static string Identifier(string key)
    {
        var parts = Regex.Split(key, @"[^A-Za-z0-9]+").Where(p => p.Length > 0).Select(p => char.ToUpperInvariant(p[0]) + p[1..]);
        var id = string.Concat(parts);
        if (id.Length == 0) id = "Setting";
        if (char.IsDigit(id[0])) id = "_" + id;
        return SyntaxFacts.GetKeywordKind(id) != SyntaxKind.None ? "@" + id : id;
    }

    static string Unique(string id, SortedDictionary<string, string> map)
    {
        var candidate = id;
        for (var i = 2; map.ContainsKey(candidate); i++) candidate = id + i;
        return candidate;
    }

    static string? ProjectDirOf(string file, string root)
    {
        for (var d = Path.GetDirectoryName(file); d is not null && d.Length >= root.Length; d = Path.GetDirectoryName(d))
            if (Directory.GetFiles(d, "*.csproj").Length > 0) return d;
        return null;
    }

    static int Line(SyntaxNode n) => n.GetLocation().GetLineSpan().StartLinePosition.Line + 1;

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
}
