using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace DevAtlas.Analyzer;

/// <summary>
/// `devatlas-analyzer convert &lt;folder&gt; [--rules mvc,webapi,config,httpcontext] [--api-route "api/{controller}/{id}"] -o report.json`
/// Phase 3 rewrites for the .NET 10 copy in src.net10/ (steps 3.4 and 3.5). Syntax only, no build needed:
///   mvc          System.Web.Mvc to ASP.NET Core MVC: usings, HttpNotFound/HttpStatusCodeResult, Json(..., AllowGet), Request APIs,
///                attributes (Bind, OutputCache, AcceptVerbs, ValidateInput, AllowHtml, ChildActionOnly)
///   webapi       ApiController to ControllerBase + [ApiController] + [Route], IHttpActionResult, RoutePrefix, FromUri,
///                ResponseType, verb attributes from Web API's naming conventions, Request.CreateResponse to StatusCode
///   config       ConfigurationManager.AppSettings / ConnectionStrings to AppConfig (backed by appsettings.json)
///   httpcontext  HttpContext.Current to HttpContextShim.Current (backed by IHttpContextAccessor)
/// What can't be rewritten safely gets a `// TODO(DevAtlas):` comment. Keeps BOM and line endings. Edits files in place.
/// </summary>
public static class Convert
{
    static readonly string[] SkipDirs = ["bin", "obj", ".git", ".vs", "node_modules", "wwwroot"];

    static readonly Dictionary<string, string?> UsingMap = new()
    {
        ["System.Web.Mvc"] = "Microsoft.AspNetCore.Mvc",
        ["System.Web.Mvc.Html"] = null, ["System.Web.Mvc.Ajax"] = null, ["System.Web.Optimization"] = null, ["System.Web.WebPages"] = null,
        ["System.Web.Mvc.Filters"] = "Microsoft.AspNetCore.Mvc.Filters",
        ["System.Web.Routing"] = "Microsoft.AspNetCore.Routing",
        ["System.Web.Http"] = "Microsoft.AspNetCore.Mvc",
        ["System.Web.Http.Description"] = null, ["System.Web.Http.Results"] = null, ["System.Web.Http.Cors"] = null,
        ["System.Web.Http.Filters"] = "Microsoft.AspNetCore.Mvc.Filters", ["System.Web.Http.Controllers"] = "Microsoft.AspNetCore.Mvc.Filters",
        ["System.Web.Http.ModelBinding"] = "Microsoft.AspNetCore.Mvc.ModelBinding",
        ["System.Web"] = "Microsoft.AspNetCore.Http",
        ["System.Web.Security"] = null, ["System.Web.SessionState"] = null, ["System.Web.Caching"] = null, ["System.Web.Hosting"] = null,
        ["System.Web.UI"] = null, ["System.Web.UI.WebControls"] = null, ["System.Web.Script.Serialization"] = null,
        ["System.Data.SqlClient"] = "Microsoft.Data.SqlClient",
        ["System.Net.Http.Formatting"] = null,
    };
    static readonly HashSet<string> FilterTypes = ["ActionFilterAttribute", "ActionExecutingContext", "ActionExecutedContext", "ResultExecutingContext",
        "ResultExecutedContext", "ExceptionContext", "IActionFilter", "IResultFilter", "IExceptionFilter", "FilterAttribute", "ExceptionFilterAttribute"];
    static readonly HashSet<string> RenderingTypes = ["SelectList", "SelectListItem", "MultiSelectList", "SelectListGroup"];

    public sealed record Change(string File, int Line, string Rule, string Before, string After);
    public sealed class Report
    {
        public List<Change> Changes { get; set; } = new();
        public List<Change> Todos { get; set; } = new();
        public int Files { get; set; }
        public int FilesChanged { get; set; }
        public int Lines { get; set; }
        public List<string> Warnings { get; set; } = new();
    }

    public static int Run(string[] args)
    {
        string? folder = null, output = null, apiRoute = null;
        var rules = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "mvc", "webapi", "config", "httpcontext" };
        for (int i = 1; i < args.Length; i++)
        {
            if (args[i] is "--rules" && i + 1 < args.Length) rules = new HashSet<string>(args[++i].Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries), StringComparer.OrdinalIgnoreCase);
            else if (args[i] is "--api-route" && i + 1 < args.Length) apiRoute = args[++i];
            else if (args[i] is "-o" or "--out" && i + 1 < args.Length) output = args[++i];
            else if (folder is null && !args[i].StartsWith('-')) folder = args[i];
        }
        if (folder is null || !Directory.Exists(folder)) { Console.Error.WriteLine("Usage: devatlas-analyzer convert <folder> [--rules mvc,webapi,config,httpcontext] [--api-route TEMPLATE] [-o report.json]"); return 2; }
        var report = Apply(Path.GetFullPath(folder), rules, apiRoute);
        var json = JsonSerializer.Serialize(report, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower });
        if (output is null) Console.Out.Write(json); else File.WriteAllText(output, json);
        return 0;
    }

    public static Report Apply(string root, ISet<string> rules, string? apiRoute)
    {
        var report = new Report();
        var controllerRoute = ApiControllerRoute(apiRoute);
        foreach (var file in Find(root, "*.cs"))
        {
            if (file.Replace('\\', '/').Contains("/DevAtlas.Migration/")) continue;   // generated
            var bytes = File.ReadAllBytes(file);
            var bom = bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF;
            var text = Encoding.UTF8.GetString(bytes, bom ? 3 : 0, bytes.Length - (bom ? 3 : 0));
            var nl = text.Contains("\r\n") ? "\r\n" : "\n";
            var rel = Path.GetRelativePath(root, file).Replace('\\', '/');
            report.Files++;
            report.Lines += text.Count(c => c == '\n') + 1;
            var tree = CSharpSyntaxTree.ParseText(text, new CSharpParseOptions(LanguageVersion.Preview), file);
            var rw = new Rewriter(rel, rules, controllerRoute, report);
            var newRoot = (CompilationUnitSyntax)rw.Visit(tree.GetCompilationUnitRoot());
            newRoot = FixUsings(newRoot, rel, rules, rw, report, nl);
            var newText = newRoot.ToFullString();
            newText = AddTodos(newText, rel, rules, report, nl);
            if (newText != text)
            {
                report.FilesChanged++;
                var outBytes = Encoding.UTF8.GetBytes(newText);
                File.WriteAllBytes(file, bom ? [0xEF, 0xBB, 0xBF, .. outBytes] : outBytes);
            }
        }
        return report;
    }

    /// <summary>"api/{controller}/{id}" -> "api/[controller]" (the part up to the controller token).</summary>
    static string ApiControllerRoute(string? template)
    {
        if (string.IsNullOrWhiteSpace(template)) return "api/[controller]";
        var i = template.IndexOf("{controller}", StringComparison.OrdinalIgnoreCase);
        return i < 0 ? "api/[controller]" : template[..i] + "[controller]";
    }

    static CompilationUnitSyntax FixUsings(CompilationUnitSyntax root, string rel, ISet<string> rules, Rewriter rw, Report report, string nl)
    {
        var text = root.ToFullString();
        var needed = new List<string>();
        if (rw.NeedsMigrationUsing) needed.Add("DevAtlas.Migration");
        var idents = root.DescendantNodes().OfType<IdentifierNameSyntax>().Select(i => i.Identifier.Text).ToHashSet();
        var hadMvc = root.Usings.Any(u => u.Name?.ToString() is "System.Web.Mvc" or "System.Web.Http");
        if (hadMvc && idents.Overlaps(FilterTypes)) needed.Add("Microsoft.AspNetCore.Mvc.Filters");
        if (hadMvc && idents.Overlaps(RenderingTypes)) needed.Add("Microsoft.AspNetCore.Mvc.Rendering");
        if (rw.NeedsHttpUsing) needed.Add("Microsoft.AspNetCore.Http");
        var seen = new HashSet<string>();
        var list = new List<UsingDirectiveSyntax>();
        foreach (var u in root.Usings)
        {
            var name = u.Name?.ToString() ?? "";
            if (u.Alias is null && u.StaticKeyword.IsKind(SyntaxKind.None) && UsingMap.TryGetValue(name, out var to) && (rules.Contains("mvc") || rules.Contains("webapi")))
            {
                report.Changes.Add(new Change(rel, Line(u), "usings", $"using {name};", to is null ? "(removed)" : $"using {to};"));
                if (to is null) { if (name.StartsWith("System.Web.Security") || name.StartsWith("System.Web.SessionState") || name.StartsWith("System.Web.Caching")) report.Todos.Add(new Change(rel, Line(u), "usings", name, "no direct ASP.NET Core equivalent")); continue; }
                if (!seen.Add(to)) continue;
                list.Add(u.WithName(SyntaxFactory.ParseName(to).WithTriviaFrom(u.Name!)));
                continue;
            }
            if (!seen.Add(u.Alias is null ? name : u.ToString())) continue;
            list.Add(u);
        }
        foreach (var n in needed)
            if (seen.Add(n))
                list.Add(SyntaxFactory.UsingDirective(SyntaxFactory.ParseName(" " + n)).WithTrailingTrivia(SyntaxFactory.EndOfLine(nl)));
        // keep the first using's leading trivia (file header comments) where it was
        if (list.Count > 0 && root.Usings.Count > 0 && list[0] != root.Usings[0])
            list[0] = list[0].WithLeadingTrivia(root.Usings[0].GetLeadingTrivia());
        return root.WithUsings(SyntaxFactory.List(list));
    }

    static readonly (string Rule, Regex Rx, string Todo)[] TodoRules =
    [
        ("mvc", new(@"\bServer\.MapPath\s*\("), "Server.MapPath is gone: inject IWebHostEnvironment and use WebRootPath/ContentRootPath."),
        ("mvc", new(@"\bSession\s*\["), "ASP.NET Core session stores strings/bytes: use HttpContext.Session.GetString/SetString or a typed wrapper."),
        ("mvc", new(@"\.SaveAs\s*\("), "IFormFile has no SaveAs: use `using var s = File.Create(path); await file.CopyToAsync(s);`."),
        ("mvc", new(@"\bTryUpdateModel\s*\("), "TryUpdateModel is async on ASP.NET Core: await TryUpdateModelAsync(...)."),
        ("mvc", new(@"\bGetUserId\s*\(\s*\)"), "ASP.NET Identity changed: use User.FindFirstValue(ClaimTypes.NameIdentifier)."),
        ("mvc", new(@"\bFormsAuthentication\."), "FormsAuthentication is gone: use HttpContext.SignInAsync/SignOutAsync with cookie authentication."),
        ("mvc", new(@"\bHttpRuntime\.Cache\b|\bHttpContext\.Cache\b"), "System.Web caching is gone: use IMemoryCache."),
        ("mvc", new(@"\bRequest\.Url\b"), "Request.Url is gone: use Request.GetDisplayUrl() (Microsoft.AspNetCore.Http.Extensions) or Request.Scheme/Host/Path."),
        ("mvc", new(@"\bResponse\.Write\s*\("), "Response.Write is async on ASP.NET Core: return Content(...) or await Response.WriteAsync(...)."),
        ("webapi", new(@"\bResponseMessage\s*\("), "ResponseMessage(HttpResponseMessage) has no equivalent: return an IActionResult (StatusCode, File, Content)."),
        ("webapi", new(@"\bnew\s+HttpResponseMessage\s*\("), "HttpResponseMessage results are not supported by ASP.NET Core controllers: return an IActionResult."),
        ("webapi", new(@"\bRequest\.(CreateResponse|CreateErrorResponse)\s*\("), "Request.CreateResponse left in place: return StatusCode(...) instead."),
        ("mvc", new(@"\bBinaryFormatter\b"), "BinaryFormatter is removed in .NET 9 and later: use System.Text.Json."),
    ];

    static string AddTodos(string text, string rel, ISet<string> rules, Report report, string nl)
    {
        var lines = text.Split('\n').ToList();
        for (var i = lines.Count - 1; i >= 0; i--)
        {
            var line = lines[i];
            var trimmed = line.TrimStart();
            if (trimmed.StartsWith("//") || trimmed.StartsWith("using ") || trimmed.StartsWith("*")) continue;
            var todos = TodoRules.Where(r => rules.Contains(r.Rule) && r.Rx.IsMatch(line)).Select(r => r.Todo).Distinct().ToList();
            if (todos.Count == 0) continue;
            var indent = Regex.Match(line, @"^\s*").Value;
            foreach (var t in todos)
            {
                if (i > 0 && lines[i - 1].Contains(t[..Math.Min(30, t.Length)])) continue;
                lines.Insert(i, $"{indent}// TODO(DevAtlas): {t}" + (nl == "\r\n" ? "\r" : ""));
                report.Todos.Add(new Change(rel, i + 1, "todo", line.Trim(), t));
            }
        }
        return string.Join('\n', lines);
    }

    sealed class Rewriter(string rel, ISet<string> rules, string controllerRoute, Report report) : CSharpSyntaxRewriter
    {
        public bool NeedsMigrationUsing { get; private set; }
        public bool NeedsHttpUsing { get; private set; }
        bool _inApiController;

        void Add(SyntaxNode original, string rule, string before, string after) => report.Changes.Add(new Change(rel, Line(original), rule, Short(before), Short(after)));
        static string Short(string s) { s = Regex.Replace(s, @"\s+", " ").Trim(); return s.Length > 160 ? s[..157] + "..." : s; }
        bool Mvc => rules.Contains("mvc");
        bool Api => rules.Contains("webapi");

        static bool DerivesFrom(ClassDeclarationSyntax c, params string[] names) =>
            c.BaseList?.Types.Any(t => names.Contains(t.Type.ToString().Split('.').Last())) == true;

        static bool HasAttr(SyntaxList<AttributeListSyntax> lists, params string[] names) =>
            lists.SelectMany(l => l.Attributes).Any(a => { var n = a.Name.ToString().Split('.').Last(); return names.Contains(n) || names.Contains(n + "Attribute") || names.Contains(n.Replace("Attribute", "")); });

        public override SyntaxNode? VisitClassDeclaration(ClassDeclarationSyntax node)
        {
            var isApi = Api && DerivesFrom(node, "ApiController");
            var was = _inApiController;
            _inApiController = isApi;
            var visited = (ClassDeclarationSyntax)base.VisitClassDeclaration(node)!;
            _inApiController = was;
            if (!isApi) return visited;
            // ApiController -> ControllerBase, with [ApiController] and a [Route] matching the old route table
            var types = visited.BaseList!.Types.Select(t => t.Type.ToString().Split('.').Last() == "ApiController"
                ? (BaseTypeSyntax)SyntaxFactory.SimpleBaseType(SyntaxFactory.ParseTypeName("ControllerBase")).WithTriviaFrom(t) : t);
            visited = visited.WithBaseList(visited.BaseList.WithTypes(SyntaxFactory.SeparatedList(types, visited.BaseList.Types.GetSeparators())));
            var attrs = new List<string>();
            if (!HasAttr(node.AttributeLists, "ApiController")) attrs.Add("ApiController");
            if (!HasAttr(node.AttributeLists, "Route", "RoutePrefix")) attrs.Add($"Route(\"{controllerRoute}\")");
            if (attrs.Count > 0)
                visited = Prepend(visited, attrs.Select(a => SyntaxFactory.Attribute(SyntaxFactory.ParseName(a.Split('(')[0]),
                    a.Contains('(') ? SyntaxFactory.ParseAttributeArgumentList(a[a.IndexOf('(')..]) : null)), Eol(node));
            Add(node, "webapi", $"class {node.Identifier.Text} : ApiController", $"[{string.Join(", ", attrs)}] class {node.Identifier.Text} : ControllerBase");
            return visited;
        }

        static string Eol(SyntaxNode n) => n.SyntaxTree.ToString().Contains("\r\n") ? "\r\n" : "\n";

        internal static SeparatedSyntaxList<AttributeSyntax> Sep(IEnumerable<AttributeSyntax> items)
        {
            var list = items.Select(i => i.WithoutTrivia()).ToList();
            return SyntaxFactory.SeparatedList(list, Enumerable.Repeat(SyntaxFactory.Token(SyntaxKind.CommaToken).WithTrailingTrivia(SyntaxFactory.Space), Math.Max(0, list.Count - 1)));
        }

        /// <summary>Put a new [..] list above a member, on its own line, keeping the member's comments and blank lines above both.</summary>
        static T Prepend<T>(T member, IEnumerable<AttributeSyntax> attrs, string eol) where T : MemberDeclarationSyntax
        {
            var lead = member.GetLeadingTrivia();
            var indent = lead.LastOrDefault(t => t.IsKind(SyntaxKind.WhitespaceTrivia));
            var list = SyntaxFactory.AttributeList(Sep(attrs)).WithLeadingTrivia(lead).WithTrailingTrivia(SyntaxFactory.EndOfLine(eol));
            var rest = (T)member.WithLeadingTrivia(indent.IsKind(SyntaxKind.None) ? SyntaxFactory.TriviaList() : SyntaxFactory.TriviaList(indent));
            return (T)rest.WithAttributeLists(rest.AttributeLists.Insert(0, list));
        }

        public override SyntaxNode? VisitMethodDeclaration(MethodDeclarationSyntax node)
        {
            var visited = (MethodDeclarationSyntax)base.VisitMethodDeclaration(node)!;
            if (!_inApiController || !node.Modifiers.Any(SyntaxKind.PublicKeyword) || node.Modifiers.Any(SyntaxKind.StaticKeyword)) return visited;
            // Web API picked the HTTP verb from the method name; ASP.NET Core needs the attribute
            if (!HasAttr(node.AttributeLists, "HttpGet", "HttpPost", "HttpPut", "HttpDelete", "HttpPatch", "AcceptVerbs", "NonAction", "Route"))
            {
                var verb = new[] { "Get", "Post", "Put", "Delete", "Patch" }.FirstOrDefault(v => node.Identifier.Text.StartsWith(v, StringComparison.Ordinal));
                if (verb is not null)
                {
                    var hasId = node.ParameterList.Parameters.Any(p => p.Identifier.Text == "id" && !HasAttr(p.AttributeLists, "FromBody"));
                    var attr = $"Http{verb}" + (hasId ? "(\"{id}\")" : "");
                    visited = Prepend(visited, [SyntaxFactory.Attribute(SyntaxFactory.ParseName($"Http{verb}"),
                        hasId ? SyntaxFactory.ParseAttributeArgumentList("(\"{id}\")") : null)], Eol(node));
                    Add(node, "webapi", node.Identifier.Text, $"[{attr}] {node.Identifier.Text}");
                }
            }
            // HttpResponseMessage built only with Request.CreateResponse -> IActionResult
            var rt = node.ReturnType.ToString();
            if ((rt == "HttpResponseMessage" || rt == "Task<HttpResponseMessage>") && !node.DescendantNodes().OfType<ObjectCreationExpressionSyntax>().Any(o => o.Type.ToString().EndsWith("HttpResponseMessage"))
                && !node.DescendantNodes().OfType<InvocationExpressionSyntax>().Any(i => i.Expression.ToString().EndsWith("ResponseMessage")))
            {
                var nt = rt == "HttpResponseMessage" ? "IActionResult" : "Task<IActionResult>";
                visited = visited.WithReturnType(SyntaxFactory.ParseTypeName(nt).WithTriviaFrom(visited.ReturnType));
                Add(node, "webapi", rt, nt);
            }
            return visited;
        }

        public override SyntaxNode? VisitIdentifierName(IdentifierNameSyntax node)
        {
            var name = node.Identifier.Text;
            string? to = null;
            if (Api && name == "IHttpActionResult") to = "IActionResult";
            else if (Mvc && name is "HttpStatusCodeResult") to = "StatusCodeResult";
            else if (Mvc && name is "HttpNotFoundResult") to = "NotFoundResult";
            else if (Mvc && name is "HttpUnauthorizedResult") to = "UnauthorizedResult";
            else if (Mvc && name is "HttpPostedFileBase") { to = "IFormFile"; NeedsHttpUsing = true; }
            else if (Mvc && name is "HttpContextBase") { to = "HttpContext"; NeedsHttpUsing = true; }
            if (to is null || node.Parent is MemberAccessExpressionSyntax ma && ma.Name == node) return base.VisitIdentifierName(node);
            Add(node, Api && name == "IHttpActionResult" ? "webapi" : "mvc", name, to);
            return node.WithIdentifier(SyntaxFactory.Identifier(to).WithTriviaFrom(node.Identifier));
        }

        public override SyntaxNode? VisitObjectCreationExpression(ObjectCreationExpressionSyntax node)
        {
            var type = node.Type.ToString().Split('.').Last();
            if (Mvc && type == "HttpStatusCodeResult" && node.ArgumentList?.Arguments.Count >= 1)
            {
                var a = node.ArgumentList.Arguments[0].Expression.ToString();
                var repl = SyntaxFactory.ParseExpression($"new StatusCodeResult({(Regex.IsMatch(a, @"^\d+$") ? a : $"(int){a}")})").WithTriviaFrom(node);
                Add(node, "mvc", node.ToString(), repl.ToString());
                if (node.ArgumentList.Arguments.Count > 1) report.Todos.Add(new Change(rel, Line(node), "mvc", node.ToString(), "the status description is dropped (HTTP/2 has none)"));
                return repl;
            }
            return base.VisitObjectCreationExpression(node);
        }

        public override SyntaxNode? VisitInvocationExpression(InvocationExpressionSyntax node)
        {
            var visited = (InvocationExpressionSyntax)base.VisitInvocationExpression(node)!;
            var expr = node.Expression.ToString();
            var args = node.ArgumentList.Arguments;
            if (Mvc && expr == "HttpNotFound")
            {
                var r = SyntaxFactory.ParseExpression("NotFound" + visited.ArgumentList).WithTriviaFrom(node);
                Add(node, "mvc", node.ToString(), r.ToString());
                return r;
            }
            if (Mvc && expr == "Json" && args.Any(a => a.Expression.ToString().Contains("JsonRequestBehavior")))
            {
                var kept = visited.ArgumentList.Arguments.Where(a => !a.Expression.ToString().Contains("JsonRequestBehavior")).ToList();
                var r = visited.WithArgumentList(visited.ArgumentList.WithArguments(SyntaxFactory.SeparatedList(kept)));
                Add(node, "mvc", node.ToString(), r.ToString());
                return r;
            }
            if (Mvc && expr.EndsWith("Request.IsAjaxRequest") && args.Count == 0)
            {
                var target = expr[..^".IsAjaxRequest".Length];
                var r = SyntaxFactory.ParseExpression($"({target}.Headers[\"X-Requested-With\"] == \"XMLHttpRequest\")").WithTriviaFrom(node);
                Add(node, "mvc", node.ToString(), r.ToString());
                return r;
            }
            if (Api && _inApiController && Regex.IsMatch(expr, @"^(this\.)?Request\.(CreateResponse|CreateErrorResponse)$") && args.Count is 1 or 2)
            {
                var code = args[0].Expression.ToString();
                var r = SyntaxFactory.ParseExpression(args.Count == 1 ? $"StatusCode((int){code})" : $"StatusCode((int){code}, {visited.ArgumentList.Arguments[1].Expression})").WithTriviaFrom(node);
                Add(node, "webapi", node.ToString(), r.ToString());
                return r;
            }
            if (Api && _inApiController && expr == "InternalServerError")
            {
                var r = SyntaxFactory.ParseExpression("StatusCode(500)").WithTriviaFrom(node);
                Add(node, "webapi", node.ToString(), r.ToString());
                return r;
            }
            if (Api && _inApiController && expr == "Content" && args.Count == 2 && args[0].Expression.ToString().Contains("HttpStatusCode"))
            {
                var r = SyntaxFactory.ParseExpression($"StatusCode((int){args[0].Expression}, {visited.ArgumentList.Arguments[1].Expression})").WithTriviaFrom(node);
                Add(node, "webapi", node.ToString(), r.ToString());
                return r;
            }
            return visited;
        }

        public override SyntaxNode? VisitMemberAccessExpression(MemberAccessExpressionSyntax node)
        {
            var text = node.ToString();
            if (rules.Contains("httpcontext") && node.Name.Identifier.Text == "Current" && node.Expression.ToString() is "HttpContext" or "System.Web.HttpContext"
                && !(node.Parent is AssignmentExpressionSyntax a && a.Left == node))
            {
                NeedsMigrationUsing = true;
                Add(node, "httpcontext", text, "HttpContextShim.Current");
                return SyntaxFactory.ParseExpression("HttpContextShim.Current").WithTriviaFrom(node);
            }
            if (rules.Contains("config") && Regex.IsMatch(text, @"^(System\.Configuration\.|System\.Web\.Configuration\.)?(ConfigurationManager|WebConfigurationManager)\.(AppSettings|ConnectionStrings)$"))
            {
                NeedsMigrationUsing = true;
                var section = node.Name.Identifier.Text;
                // ConnectionStrings["x"].ConnectionString -> AppConfig.ConnectionStrings["x"]
                if (section == "ConnectionStrings" && node.Parent is ElementAccessExpressionSyntax ea && ea.Parent is MemberAccessExpressionSyntax outer && outer.Name.Identifier.Text == "ConnectionString")
                    return SyntaxFactory.ParseExpression($"AppConfig.{section}").WithTriviaFrom(node);
                Add(node, "config", text, $"AppConfig.{section}");
                return SyntaxFactory.ParseExpression($"AppConfig.{section}").WithTriviaFrom(node);
            }
            if (rules.Contains("config") && node.Name.Identifier.Text == "ConnectionString" && node.Expression is ElementAccessExpressionSyntax ce
                && Regex.IsMatch(ce.Expression.ToString(), @"(ConfigurationManager|WebConfigurationManager)\.ConnectionStrings$"))
            {
                NeedsMigrationUsing = true;
                var r = SyntaxFactory.ParseExpression($"AppConfig.ConnectionStrings{ce.ArgumentList}").WithTriviaFrom(node);
                Add(node, "config", text, r.ToString());
                return r;
            }
            if (Mvc && Regex.IsMatch(text, @"^(this\.)?(HttpContext\.)?Request\.QueryString$"))
            {
                Add(node, "mvc", text, text.Replace("QueryString", "Query"));
                return node.WithName(SyntaxFactory.IdentifierName("Query").WithTriviaFrom(node.Name));
            }
            if (Mvc && Regex.IsMatch(text, @"^(this\.)?(HttpContext\.)?Request\.HttpMethod$"))
            {
                Add(node, "mvc", text, text.Replace("HttpMethod", "Method"));
                return node.WithName(SyntaxFactory.IdentifierName("Method").WithTriviaFrom(node.Name));
            }
            if (Mvc && Regex.IsMatch(text, @"^(this\.)?Request\.UserHostAddress$"))
            {
                var r = SyntaxFactory.ParseExpression("HttpContext.Connection.RemoteIpAddress?.ToString()").WithTriviaFrom(node);
                Add(node, "mvc", text, r.ToString());
                return r;
            }
            if (Mvc && node.Name.Identifier.Text == "Value" && node.Expression is ElementAccessExpressionSyntax ck && Regex.IsMatch(ck.Expression.ToString(), @"^(this\.)?Request\.Cookies$"))
            {
                var r = SyntaxFactory.ParseExpression($"{ck.Expression}{ck.ArgumentList}").WithTriviaFrom(node);
                Add(node, "mvc", text, r.ToString());
                return r;
            }
            return base.VisitMemberAccessExpression(node);
        }

        public override SyntaxNode? VisitAttributeList(AttributeListSyntax node)
        {
            var visited = (AttributeListSyntax)base.VisitAttributeList(node)!;
            var kept = new List<AttributeSyntax>();
            var changed = false;
            foreach (var a in visited.Attributes)
            {
                var name = a.Name.ToString().Split('.').Last().Replace("Attribute", "");
                var args = a.ArgumentList?.Arguments ?? default;
                switch (name)
                {
                    case "ValidateInput" or "AllowHtml" or "ChildActionOnly" or "HandleError" when Mvc:
                        Add(node, "mvc", $"[{a}]", "(removed: no ASP.NET Core equivalent needed)");
                        continue;
                    case "OutputCache" when Mvc:
                        var duration = args.FirstOrDefault(x => x.NameEquals?.Name.Identifier.Text == "Duration");
                        if (duration is not null)
                        {
                            kept.Add(SyntaxFactory.Attribute(SyntaxFactory.ParseName("ResponseCache"), SyntaxFactory.ParseAttributeArgumentList($"(Duration = {duration.Expression})")).WithTriviaFrom(a));
                            Add(node, "mvc", $"[{a}]", $"[ResponseCache(Duration = {duration.Expression})]");
                            report.Todos.Add(new Change(rel, Line(node), "mvc", $"[{a}]", "OutputCache became ResponseCache (client caching); add app.UseOutputCache() and [OutputCache] for server caching"));
                        }
                        else Add(node, "mvc", $"[{a}]", "(removed)");
                        continue;
                    case "Bind" when Mvc && args.Count >= 1 && args.Any(x => x.NameEquals?.Name.Identifier.Text == "Include"):
                        var inc = args.First(x => x.NameEquals?.Name.Identifier.Text == "Include").Expression;
                        kept.Add(a.WithArgumentList(SyntaxFactory.ParseAttributeArgumentList($"({inc})")));
                        Add(node, "mvc", $"[{a}]", $"[Bind({inc})]");
                        continue;
                    case "AcceptVerbs" when Mvc && args.Count == 1 && Regex.IsMatch(args[0].ToString(), @"^HttpVerbs\.(Get|Post|Put|Delete|Patch|Head|Options)$"):
                        var verb = args[0].ToString().Split('.')[1];
                        kept.Add(SyntaxFactory.Attribute(SyntaxFactory.ParseName($"Http{verb}")).WithTriviaFrom(a));
                        Add(node, "mvc", $"[{a}]", $"[Http{verb}]");
                        continue;
                    case "FromUri" when Api:
                        kept.Add(a.WithName(SyntaxFactory.ParseName("FromQuery").WithTriviaFrom(a.Name)));
                        Add(node, "webapi", $"[{a}]", "[FromQuery]");
                        continue;
                    case "RoutePrefix" when Api:
                        kept.Add(a.WithName(SyntaxFactory.ParseName("Route").WithTriviaFrom(a.Name)));
                        Add(node, "webapi", $"[{a}]", $"[Route{a.ArgumentList}]");
                        continue;
                    case "ResponseType" when Api && args.Count == 1:
                        kept.Add(SyntaxFactory.Attribute(SyntaxFactory.ParseName("ProducesResponseType"), SyntaxFactory.ParseAttributeArgumentList($"({args[0]}, 200)")).WithTriviaFrom(a));
                        Add(node, "webapi", $"[{a}]", $"[ProducesResponseType({args[0]}, 200)]");
                        continue;
                }
                kept.Add(a);
            }
            changed |= kept.Count != visited.Attributes.Count || kept.Where((k, i) => k != visited.Attributes[i]).Any();
            if (!changed) return visited;
            if (kept.Count == 0) return null;   // the whole [..] list goes; its leading trivia goes with it
            return visited.WithAttributes(Sep(kept));
        }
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
