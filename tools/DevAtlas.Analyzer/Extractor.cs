using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace DevAtlas.Analyzer;

/// <summary>Turns Roslyn symbols into the DevAtlas code model: types, members, resolved calls, data access, DI and entry points.</summary>
public sealed partial class Extractor(CodeModel model, Func<string, string> rel, int maxFiles)
{
    readonly Dictionary<string, TypeModel> types = new(StringComparer.Ordinal);
    readonly HashSet<SyntaxTree> ownTrees = new();
    readonly Dictionary<string, Dictionary<string, int>> namespaces = new();
    int files;

    static readonly HashSet<string> EfWrite = ["Add", "AddAsync", "AddRange", "AddRangeAsync", "Remove", "RemoveRange", "Update", "UpdateRange", "Attach",
        "ExecuteUpdate", "ExecuteUpdateAsync", "ExecuteDelete", "ExecuteDeleteAsync", "AddObject", "DeleteObject", "InsertOnSubmit", "DeleteOnSubmit"];
    static readonly HashSet<string> DbSetTypes = ["DbSet", "IDbSet", "DbQuery", "ObjectSet", "IObjectSet", "Table", "ITable"];

    [GeneratedRegex(@"\b(select|insert\s+into|update|delete\s+from|merge\s+into|exec|execute|truncate\s+table)\b", RegexOptions.IgnoreCase)]
    private static partial Regex SqlLike();
    [GeneratedRegex(@"^(?:\[?dbo\]?\.)?\[?(?:usp|sp|proc|up)_?\w+\]?$", RegexOptions.IgnoreCase)]
    private static partial Regex ProcName();
    [GeneratedRegex(@"^(?:this\.)?_?\w*(?:db|context|ctx|dbcontext|entities)\w*\.(\w+)$", RegexOptions.IgnoreCase)]
    private static partial Regex EfContextMember();

    public void Add(Unit unit)
    {
        foreach (var tree in unit.Trees) ownTrees.Add(tree);
        foreach (var tree in unit.Trees)
        {
            if (++files > maxFiles) return;
            var sm = unit.Compilation.GetSemanticModel(tree, ignoreAccessibility: true);
            var root = tree.GetCompilationUnitRoot();
            var project = unit.ProjectOf?.Invoke(tree.FilePath) ?? unit.Project;
            var usings = root.Usings.Select(u => u.Name?.ToString() ?? "").Where(n => n.Length > 0).ToList();
            var counts = namespaces.TryGetValue(project, out var c) ? c : namespaces[project] = new();
            foreach (var u in root.DescendantNodes().OfType<UsingDirectiveSyntax>())
                if (u.Name?.ToString() is { Length: > 0 } n && u.Alias is null) counts[n] = counts.GetValueOrDefault(n) + 1;

            foreach (var decl in root.DescendantNodes().OfType<BaseTypeDeclarationSyntax>())
                AddType(decl, sm, project, usings);
            foreach (var inv in root.DescendantNodes().OfType<InvocationExpressionSyntax>())
                Di.Scan(inv, sm, project, rel(tree.FilePath), model.Di);
            if (root.Members.OfType<GlobalStatementSyntax>().Any())
                model.EntryPoints.Add(new EntryPoint("top_level", rel(tree.FilePath), $"{Path.GetFileName(tree.FilePath)} (top-level statements)", rel(tree.FilePath),
                    root.Members.OfType<GlobalStatementSyntax>().First().GetLocation().GetLineSpan().StartLinePosition.Line + 1, project));
        }
    }

    public void Finish()
    {
        model.Types = types.Values.OrderBy(t => t.FullName, StringComparer.Ordinal).ToList();
        foreach (var p in model.Projects)
            if (namespaces.TryGetValue(p.Name, out var ns) || (p.Load == "source-only" && namespaces.TryGetValue("(source)", out ns)))
                p.NamespacesUsed = ns.OrderByDescending(kv => kv.Value).Take(60).ToDictionary(kv => kv.Key, kv => kv.Value);
        model.Stats.Files = Math.Min(files, maxFiles);
        model.Stats.Types = model.Types.Count;
        model.Stats.Methods = model.Types.Sum(t => t.Members.Count(m => m.Kind == "method"));
        var calls = model.Types.SelectMany(t => t.Members).Where(m => m.Facts is not null).SelectMany(m => m.Facts!.Calls).ToList();
        model.Stats.Calls = calls.Count;
        model.Stats.CallsInSource = calls.Count(c => c.InSource);
        model.Stats.CallsExternal = calls.Count(c => !c.InSource && c.Target is not null);
        model.Stats.CallsUnresolved = calls.Count(c => c.Target is null);
        model.Stats.DiRegistrations = model.Di.Count;
        AddEntryPoints();
    }

    // ------------------------------------------------------------------ types and members

    void AddType(BaseTypeDeclarationSyntax decl, SemanticModel sm, string project, List<string> usings)
    {
        if (sm.GetDeclaredSymbol(decl) is not INamedTypeSymbol sym) return;
        var full = FullName(sym);
        var file = rel(decl.SyntaxTree.FilePath);
        var (line, end) = Lines(decl);
        if (!types.TryGetValue(full, out var t))
        {
            t = new TypeModel
            {
                Kind = decl switch
                {
                    InterfaceDeclarationSyntax => "interface",
                    StructDeclarationSyntax => "struct",
                    RecordDeclarationSyntax => "record",
                    EnumDeclarationSyntax => "enum",
                    _ => "class",
                },
                Name = sym.Name,
                Namespace = sym.ContainingNamespace is { IsGlobalNamespace: false } ns ? ns.ToDisplayString() : "",
                FullName = full,
                Symbol = DocumentationCommentId.CreateDeclarationId(sym) ?? full,
                Project = project,
                File = file,
                Line = line,
                EndLine = end,
                Outer = sym.ContainingType is { } outer ? FullName(outer) : null,
                Usings = usings,
                TypeParameters = sym.TypeParameters.Select(p => p.Name).ToList(),
            };
            types[full] = t;
            if (sym.BaseType is { SpecialType: not SpecialType.System_Object and not SpecialType.System_ValueType and not SpecialType.System_Enum } bt && bt.TypeKind != TypeKind.Error)
            {
                if (InSource(bt)) t.BaseIds.Add(FullName(bt));
            }
            foreach (var i in sym.Interfaces.Where(i => i.TypeKind != TypeKind.Error && InSource(i))) t.BaseIds.Add(FullName(i));
            for (var b = sym.BaseType; b is not null && b.SpecialType != SpecialType.System_Object; b = b.BaseType) t.AllBases.Add(b.Name);
            foreach (var i in sym.AllInterfaces) t.AllBases.Add(i.Name);
            t.AllBases = t.AllBases.Distinct().ToList();
        }
        else
        {
            t.Files.Add(file);
            // prefer the hand-written part over designer files for the type's location
            if (t.File.EndsWith(".designer.cs", StringComparison.OrdinalIgnoreCase) && !file.EndsWith(".designer.cs", StringComparison.OrdinalIgnoreCase))
                (t.File, t.Line, t.EndLine) = (file, line, end);
        }
        if (!t.Files.Contains(file)) t.Files.Insert(0, file);
        if (decl.BaseList is { } bl)
            foreach (var b in bl.Types)
            {
                var text = (b is PrimaryConstructorBaseTypeSyntax p ? p.Type : b.Type).ToString();
                if (!t.Bases.Contains(text)) t.Bases.Add(text);
            }
        t.Attributes.AddRange(Attributes(decl.AttributeLists, sm));
        foreach (var m in decl.Modifiers) if (!t.Modifiers.Contains(m.Text)) t.Modifiers.Add(m.Text);

        if (decl is TypeDeclarationSyntax td && td.ParameterList is { } pl)   // primary constructors and positional records
        {
            foreach (var p in pl.Parameters)
            {
                var pm = Param(p, sm);
                t.PrimaryParams.Add(pm);
                t.Fields[pm.Name] = pm.Type;
                t.Fields[char.ToLowerInvariant(pm.Name[0]) + pm.Name[1..]] = pm.Type;
                if (decl is RecordDeclarationSyntax)
                    t.Members.Add(new MemberModel { Kind = "property", Name = p.Identifier.Text, Type = pm.Type, Line = line, EndLine = line, File = file,
                        Modifiers = ["public"], Accessors = ["get", "init"], Symbol = $"P:{full}.{p.Identifier.Text}" });
            }
        }

        if (decl is EnumDeclarationSyntax ed)
        {
            foreach (var em in ed.Members)
                t.Members.Add(new MemberModel { Kind = "enum_value", Name = em.Identifier.Text, File = file, Line = Lines(em).line, EndLine = Lines(em).line,
                    Symbol = $"F:{full}.{em.Identifier.Text}" });
            return;
        }
        if (decl is not TypeDeclarationSyntax tds) return;
        foreach (var member in tds.Members)
        {
            switch (member)
            {
                case MethodDeclarationSyntax md:
                    t.Members.Add(Method(md, md.Identifier.Text, "method", md.ReturnType.ToString(), md.ParameterList, (SyntaxNode?)md.Body ?? md.ExpressionBody, sm, file));
                    break;
                case ConstructorDeclarationSyntax cd:
                    t.Members.Add(Method(cd, ".ctor", "constructor", null, cd.ParameterList, (SyntaxNode?)cd.Body ?? cd.ExpressionBody, sm, file, cd.Initializer));
                    break;
                case OperatorDeclarationSyntax od:
                    t.Members.Add(Method(od, sm.GetDeclaredSymbol(od)?.Name ?? "op", "method", od.ReturnType.ToString(), od.ParameterList, (SyntaxNode?)od.Body ?? od.ExpressionBody, sm, file));
                    break;
                case ConversionOperatorDeclarationSyntax co:
                    t.Members.Add(Method(co, sm.GetDeclaredSymbol(co)?.Name ?? "op", "method", co.Type.ToString(), co.ParameterList, (SyntaxNode?)co.Body ?? co.ExpressionBody, sm, file));
                    break;
                case DestructorDeclarationSyntax dd:
                    t.Members.Add(Method(dd, "Finalize", "method", "void", dd.ParameterList, (SyntaxNode?)dd.Body ?? dd.ExpressionBody, sm, file));
                    break;
                case PropertyDeclarationSyntax pd:
                    t.Fields[pd.Identifier.Text] = pd.Type.ToString();
                    t.Members.Add(Property(pd, pd.Identifier.Text, pd.Type.ToString(), pd.AccessorList, pd.ExpressionBody, sm, file));
                    break;
                case IndexerDeclarationSyntax ix:
                    t.Members.Add(Property(ix, "this[]", ix.Type.ToString(), ix.AccessorList, ix.ExpressionBody, sm, file));
                    break;
                case EventDeclarationSyntax ev:
                    t.Members.Add(new MemberModel { Kind = "event", Name = ev.Identifier.Text, Type = ev.Type.ToString(), File = file, Line = Lines(ev).line, EndLine = Lines(ev).end,
                        Modifiers = ev.Modifiers.Select(x => x.Text).ToList(), Attributes = Attributes(ev.AttributeLists, sm), Symbol = Id(sm.GetDeclaredSymbol(ev)) });
                    break;
                case BaseFieldDeclarationSyntax fd:
                    foreach (var v in fd.Declaration.Variables)
                    {
                        t.Fields[v.Identifier.Text] = fd.Declaration.Type.ToString();
                        t.Members.Add(new MemberModel { Kind = fd is EventFieldDeclarationSyntax ? "event" : "field", Name = v.Identifier.Text, Type = fd.Declaration.Type.ToString(),
                            File = file, Line = Lines(fd).line, EndLine = Lines(fd).end, Modifiers = fd.Modifiers.Select(x => x.Text).ToList(),
                            Attributes = Attributes(fd.AttributeLists, sm), Symbol = Id(sm.GetDeclaredSymbol(v)) });
                    }
                    break;
            }
        }
    }

    MemberModel Method(BaseMethodDeclarationSyntax decl, string name, string kind, string? returnType, ParameterListSyntax pl, SyntaxNode? body, SemanticModel sm, string file,
        ConstructorInitializerSyntax? init = null)
    {
        var sym = sm.GetDeclaredSymbol(decl) as IMethodSymbol;
        var (line, end) = Lines(decl);
        var m = new MemberModel
        {
            Kind = kind, Name = name, ReturnType = returnType, File = file, Line = line, EndLine = end, Symbol = Id(sym),
            Params = pl.Parameters.Select(p => Param(p, sm)).ToList(),
            Modifiers = decl.Modifiers.Select(x => x.Text).ToList(),
            Attributes = Attributes(decl.AttributeLists, sm),
            Overrides = sym?.OverriddenMethod is { } o ? Id(o.OriginalDefinition) : null,
            Implements = sym is null ? null : ImplementedInterfaceMember(sym),
        };
        var nodes = new List<SyntaxNode>();
        if (init is not null) nodes.Add(init);
        if (body is not null) nodes.Add(body);
        m.Facts = Facts(nodes, sm);
        return m;
    }

    MemberModel Property(BasePropertyDeclarationSyntax decl, string name, string type, AccessorListSyntax? accessors, ArrowExpressionClauseSyntax? arrow, SemanticModel sm, string file)
    {
        var sym = sm.GetDeclaredSymbol(decl);
        var (line, end) = Lines(decl);
        var nodes = new List<SyntaxNode>();
        var acc = new List<string>();
        if (accessors is not null)
            foreach (var a in accessors.Accessors)
            {
                acc.Add(a.Keyword.Text);
                if (((SyntaxNode?)a.Body ?? a.ExpressionBody) is { } b) nodes.Add(b);
            }
        if (arrow is not null) { acc = ["get"]; nodes.Add(arrow); }
        return new MemberModel
        {
            Kind = "property", Name = name, Type = type, Accessors = acc, File = file, Line = line, EndLine = end, Symbol = Id(sym),
            Modifiers = decl.Modifiers.Select(x => x.Text).ToList(), Attributes = Attributes(decl.AttributeLists, sm),
            Implements = sym is null ? null : ImplementedInterfaceMember(sym),
            Facts = nodes.Count > 0 ? Facts(nodes, sm) : new Facts(),
        };
    }

    static string? ImplementedInterfaceMember(ISymbol sym)
    {
        var owner = sym.ContainingType;
        if (owner is null || owner.TypeKind == TypeKind.Interface) return null;
        foreach (var i in owner.AllInterfaces)
            foreach (var im in i.GetMembers(sym.Name))
                if (SymbolEqualityComparer.Default.Equals(owner.FindImplementationForInterfaceMember(im), sym))
                    return Id(im.OriginalDefinition);
        return null;
    }

    // ------------------------------------------------------------------ facts inside a body

    Facts Facts(IEnumerable<SyntaxNode> nodes, SemanticModel sm)
    {
        var f = new Facts();
        var seenData = new HashSet<(string, string)>();
        void Data(string kind, string target, string via, int line)
        {
            if (seenData.Add((kind, target.ToLowerInvariant())) && f.Data.Count < 40) f.Data.Add(new DataModel(kind, target, via, line));
        }
        foreach (var root in nodes)
        {
            foreach (var n in root.DescendantNodesAndSelf(x => x is not BaseTypeDeclarationSyntax))
            {
                switch (n)
                {
                    case InvocationExpressionSyntax inv when f.Calls.Count < 400:
                        var call = Call(inv, sm);
                        if (call is null) break;
                        f.Calls.Add(call);
                        if (inv.Expression is MemberAccessExpressionSyntax ma)
                        {
                            var recvType = sm.GetTypeInfo(ma.Expression).Type;
                            if (recvType is INamedTypeSymbol nt && nt.TypeKind != TypeKind.Error && DbSetTypes.Contains(nt.Name))
                            {
                                var entity = nt.TypeArguments.FirstOrDefault()?.Name;
                                var target = ma.Expression switch
                                {
                                    MemberAccessExpressionSyntax inner => inner.Name.Identifier.Text,
                                    IdentifierNameSyntax id => id.Identifier.Text,
                                    _ => entity,
                                };
                                if (target is not null) Data(EfWrite.Contains(call.Name) ? "write" : "read", target, "ef", call.Line);
                            }
                            else if (recvType is null or { TypeKind: TypeKind.Error } && EfContextMember().Match(call.Recv) is { Success: true } em && char.IsUpper(em.Groups[1].Value[0]))
                            {
                                Data(EfWrite.Contains(call.Name) ? "write" : "read", em.Groups[1].Value, "ef", call.Line);
                            }
                        }
                        break;
                    case BaseObjectCreationExpressionSyntax oc when f.News.Count < 200:
                        var ctor = sm.GetSymbolInfo(oc).Symbol as IMethodSymbol;
                        var created = sm.GetTypeInfo(oc).Type as INamedTypeSymbol;
                        var typeText = oc is ObjectCreationExpressionSyntax o ? o.Type.ToString() : created?.ToDisplayString(SymbolDisplayFormat.MinimallyQualifiedFormat) ?? "?";
                        f.News.Add(new NewModel(typeText, Line(oc), ctor is not null && InSource(ctor) ? Id(ctor.OriginalDefinition) : null,
                            created is not null && created.TypeKind != TypeKind.Error ? FullName(created) : null));
                        break;
                    case IdentifierNameSyntax or MemberAccessExpressionSyntax when IsMethodGroup(n) && f.Calls.Count < 400:
                        if (sm.GetSymbolInfo(n).Symbol is IMethodSymbol mg && InSource(mg))
                        {
                            var nm = n is MemberAccessExpressionSyntax mae ? mae.Name.Identifier.Text : ((IdentifierNameSyntax)n).Identifier.Text;
                            f.Calls.Add(new CallModel { Name = nm, Kind = "ref", Line = Line(n), Target = Id(mg.OriginalDefinition), TargetName = $"{mg.ContainingType.Name}.{mg.Name}",
                                TargetType = FullName(mg.ContainingType), InSource = true, RecvKind = "none" });
                        }
                        break;
                    case LiteralExpressionSyntax { RawKind: (int)SyntaxKind.StringLiteralExpression } lit when f.Strings.Count < 30:
                        var text = lit.Token.ValueText;
                        if (text.Length is >= 4 and < 4000 && (SqlLike().IsMatch(text) || ProcName().IsMatch(text.Trim()))) f.Strings.Add(new StringModel(text, Line(lit)));
                        break;
                    case InterpolatedStringExpressionSyntax istr when f.Strings.Count < 30:
                        var itext = string.Concat(istr.Contents.Select(c => c is InterpolatedStringTextSyntax t ? t.TextToken.ValueText : "{x}"));
                        if (itext.Length is >= 4 and < 4000 && SqlLike().IsMatch(itext)) f.Strings.Add(new StringModel(itext, Line(istr)));
                        break;
                }
            }
        }
        return f;
    }

    static bool IsMethodGroup(SyntaxNode n)
    {
        if (n.Parent is MemberAccessExpressionSyntax pm && pm.Name == n) return false;   // handled at the outer node
        if (n.Parent is InvocationExpressionSyntax) return false;
        return n.Parent is ArgumentSyntax || n.Parent is AssignmentExpressionSyntax { RawKind: (int)SyntaxKind.AddAssignmentExpression or (int)SyntaxKind.SimpleAssignmentExpression } a && a.Right == n;
    }

    CallModel? Call(InvocationExpressionSyntax inv, SemanticModel sm)
    {
        var c = new CallModel { Line = Line(inv) };
        switch (inv.Expression)
        {
            case IdentifierNameSyntax id: c.Name = id.Identifier.Text; break;
            case GenericNameSyntax g: c.Name = g.Identifier.Text; break;
            case MemberAccessExpressionSyntax ma:
                c.Name = ma.Name.Identifier.Text;
                switch (ma.Expression)
                {
                    case ThisExpressionSyntax: c.RecvKind = "this"; break;
                    case BaseExpressionSyntax: c.RecvKind = "base"; break;
                    case IdentifierNameSyntax rid: c.RecvKind = "ident"; c.Recv = rid.Identifier.Text; break;
                    case MemberAccessExpressionSyntax { Expression: ThisExpressionSyntax } tm: c.RecvKind = "ident"; c.Recv = tm.Name.Identifier.Text; break;
                    default: c.RecvKind = "other"; c.Recv = Trim(ma.Expression.ToString(), 80); break;
                }
                break;
            case MemberBindingExpressionSyntax mb:
                c.Name = mb.Name.Identifier.Text;
                c.RecvKind = "other";
                c.Recv = Trim(inv.FirstAncestorOrSelf<ConditionalAccessExpressionSyntax>()?.Expression.ToString() ?? "", 80);
                break;
            default: return null;
        }
        if (c.Name.Length == 0) return null;
        var args = inv.ArgumentList.Arguments;
        c.Argc = args.Count;
        c.Strings = args.Take(3).Select(a => a.Expression switch
        {
            LiteralExpressionSyntax { RawKind: (int)SyntaxKind.StringLiteralExpression } l => l.Token.ValueText,
            InvocationExpressionSyntax { Expression: IdentifierNameSyntax { Identifier.Text: "nameof" } } nof => nof.ArgumentList.Arguments.FirstOrDefault()?.Expression.ToString().Split('.').Last().Trim(),
            _ => (string?)null,
        }).ToList();

        var info = sm.GetSymbolInfo(inv);
        var sym = info.Symbol as IMethodSymbol;
        if (sym is null && info.CandidateSymbols.Length > 0)
        {
            var cands = info.CandidateSymbols.OfType<IMethodSymbol>().ToList();
            if (cands.Count == 1) sym = cands[0];
            else if (cands.Count > 1)
            {
                c.Candidates = cands.Where(InSource).Select(x => Id(x.OriginalDefinition)).Distinct().Take(6).ToList();
                if (c.Candidates.Count == 0) c.Candidates = null;
                else c.InSource = true;
            }
        }
        if (sym is not null)
        {
            if (sym.MethodKind == MethodKind.DelegateInvoke) return c;
            var def = (sym.ReducedFrom ?? sym).OriginalDefinition;
            c.Target = Id(def);
            c.TargetName = $"{def.ContainingType?.Name}.{def.Name}";
            c.TargetType = def.ContainingType is { } ct ? FullName(ct) : null;
            c.InSource = InSource(def);
        }
        return c;
    }

    // ------------------------------------------------------------------ helpers

    ParamModel Param(ParameterSyntax p, SemanticModel sm)
    {
        var t = p.Type is null ? null : sm.GetTypeInfo(p.Type).Type;
        var attrs = p.AttributeLists.Count > 0 ? Attributes(p.AttributeLists, sm) : null;
        return new ParamModel(p.Identifier.Text, p.Type?.ToString() ?? "", t is INamedTypeSymbol nt && nt.TypeKind != TypeKind.Error ? FullName(nt) : null, attrs);
    }

    static List<AttributeModel> Attributes(SyntaxList<AttributeListSyntax> lists, SemanticModel sm)
    {
        var outList = new List<AttributeModel>();
        foreach (var a in lists.SelectMany(l => l.Attributes))
        {
            var name = a.Name.ToString().Split('.').Last();
            if (name.EndsWith("Attribute", StringComparison.Ordinal) && name.Length > 9) name = name[..^9];
            var args = (a.ArgumentList?.Arguments ?? default).Select(x => x.Expression switch
            {
                LiteralExpressionSyntax { RawKind: (int)SyntaxKind.StringLiteralExpression } l => l.Token.ValueText,
                InvocationExpressionSyntax { Expression: IdentifierNameSyntax { Identifier.Text: "nameof" } } nof => nof.ArgumentList.Arguments.FirstOrDefault()?.Expression.ToString().Split('.').Last().Trim(),
                _ => null,
            }).Where(s => s is not null).Select(s => s!).ToList();
            var full = sm.GetSymbolInfo(a).Symbol?.ContainingType is { TypeKind: not TypeKind.Error } at ? FullName(at) : null;
            var text = a.ToString();
            outList.Add(new AttributeModel(name, args, full, text.Length > 300 ? text[..300] : text));
        }
        return outList;
    }

    bool InSource(ISymbol s) => s.Locations.Any(l => l.IsInSource && l.SourceTree is not null && ownTrees.Contains(l.SourceTree));

    public static string FullName(INamedTypeSymbol t)
    {
        t = t.OriginalDefinition;
        var name = t.Name;
        if (t.ContainingType is { } outer) return FullName(outer) + "." + name;
        return t.ContainingNamespace is { IsGlobalNamespace: false } ns ? ns.ToDisplayString() + "." + name : name;
    }

    static string Id(ISymbol? s) => s is null ? "" : DocumentationCommentId.CreateDeclarationId(s) ?? s.ToDisplayString();
    static int Line(SyntaxNode n) => n.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
    static (int line, int end) Lines(SyntaxNode n)
    {
        var span = n.GetLocation().GetLineSpan();
        // report the declaration line (after attributes), like editors do
        var start = n is MemberDeclarationSyntax md && md.AttributeLists.Count > 0 ? md.AttributeLists.Last().GetLocation().GetLineSpan().EndLinePosition.Line + 2 : span.StartLinePosition.Line + 1;
        if (n is BaseTypeDeclarationSyntax bt) start = bt.Identifier.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        else if (n is MethodDeclarationSyntax m) start = m.Identifier.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        else if (n is PropertyDeclarationSyntax p) start = p.Identifier.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        else if (n is ConstructorDeclarationSyntax c) start = c.Identifier.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        return (start, span.EndLinePosition.Line + 1);
    }
    static string Trim(string s, int max) => s.Length > max ? s[..max] : s;

    // ------------------------------------------------------------------ entry points

    void AddEntryPoints()
    {
        foreach (var t in model.Types)
        {
            var bases = new HashSet<string>(t.AllBases);
            foreach (var m in t.Members)
            {
                var id = $"{t.FullName}.{m.Name}";
                if (m.Kind == "method" && m.Name == "Main" && m.Modifiers.Contains("static"))
                    model.EntryPoints.Add(new EntryPoint("main", id, $"{t.Name}.Main", m.File, m.Line, t.Project));
                if (m.Kind == "method" && m.Attributes.Any(a => a.Name is "FunctionName" or "Function"))
                    model.EntryPoints.Add(new EntryPoint("azure_function", id, $"{t.Name}.{m.Name}", m.File, m.Line, t.Project));
                if (m.Kind == "method" && bases.Contains("HttpApplication") && m.Name is "Application_Start" or "Application_BeginRequest" or "Application_Error")
                    model.EntryPoints.Add(new EntryPoint("global_asax", id, $"{t.Name}.{m.Name}", m.File, m.Line, t.Project));
                if (m.Kind == "method" && t.Name == "Startup" && m.Name is "Configure" or "ConfigureServices" or "Configuration")
                    model.EntryPoints.Add(new EntryPoint("startup", id, $"{t.Name}.{m.Name}", m.File, m.Line, t.Project));
            }
            if (t.Kind == "class" && (bases.Contains("BackgroundService") || bases.Contains("IHostedService")))
                model.EntryPoints.Add(new EntryPoint("hosted_service", t.FullName, t.Name, t.File, t.Line, t.Project));
            if (t.Kind == "interface" && t.Attributes.Any(a => a.Name == "ServiceContract"))
                model.EntryPoints.Add(new EntryPoint("wcf_contract", t.FullName, t.Name, t.File, t.Line, t.Project));
            if (t.Kind == "class" && (bases.Contains("Hub") || bases.Contains("PersistentConnection")))
                model.EntryPoints.Add(new EntryPoint("signalr_hub", t.FullName, t.Name, t.File, t.Line, t.Project));
            if (t.Kind == "class" && bases.Any(b => b is "IHttpHandler" or "IHttpAsyncHandler" or "IHttpModule"))
                model.EntryPoints.Add(new EntryPoint("http_handler", t.FullName, t.Name, t.File, t.Line, t.Project));
        }
    }
}
