using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace DevAtlas.Analyzer;

/// <summary>
/// Finds dependency-injection registrations: Microsoft.Extensions.DependencyInjection, Autofac, Unity, Ninject,
/// Simple Injector, Castle Windsor and StructureMap/Lamar. Works from syntax, confirmed by symbols when references resolve.
/// </summary>
public static class Di
{
    static readonly Dictionary<string, string> MsLifetimes = new()
    {
        ["AddScoped"] = "scoped", ["AddTransient"] = "transient", ["AddSingleton"] = "singleton",
        ["TryAddScoped"] = "scoped", ["TryAddTransient"] = "transient", ["TryAddSingleton"] = "singleton",
        ["AddKeyedScoped"] = "scoped", ["AddKeyedTransient"] = "transient", ["AddKeyedSingleton"] = "singleton",
        ["TryAddEnumerable"] = "unknown", ["AddHostedService"] = "singleton", ["AddDbContext"] = "scoped", ["AddDbContextPool"] = "scoped",
        ["AddDbContextFactory"] = "singleton", ["AddHttpClient"] = "transient",
    };
    static readonly Dictionary<string, string> ChainLifetimes = new()
    {
        // Autofac
        ["InstancePerLifetimeScope"] = "scoped", ["SingleInstance"] = "singleton", ["InstancePerDependency"] = "transient", ["InstancePerRequest"] = "request",
        ["InstancePerMatchingLifetimeScope"] = "scoped",
        // Ninject
        ["InSingletonScope"] = "singleton", ["InRequestScope"] = "request", ["InTransientScope"] = "transient", ["InThreadScope"] = "thread",
        // Windsor
        ["LifestyleTransient"] = "transient", ["LifestyleSingleton"] = "singleton", ["LifestylePerWebRequest"] = "request", ["LifestyleScoped"] = "scoped",
        ["LifestylePerThread"] = "thread",
        // StructureMap / Lamar
        ["Singleton"] = "singleton", ["ContainerScoped"] = "scoped", ["Transient"] = "transient", ["Scoped"] = "scoped",
    };

    public static void Scan(InvocationExpressionSyntax inv, SemanticModel sm, string project, string file, List<DiRegistration> output)
    {
        if (output.Count >= 5000) return;
        var (name, generics) = NameOf(inv.Expression);
        if (name is null) return;
        var receiver = inv.Expression is MemberAccessExpressionSyntax ma ? ma.Expression : null;
        var recvText = receiver?.ToString() ?? "";
        var ns = (sm.GetSymbolInfo(inv).Symbol ?? sm.GetSymbolInfo(inv).CandidateSymbols.FirstOrDefault())?.ContainingNamespace?.ToDisplayString() ?? "";

        DiRegistration New(string container, string? service, string? impl, string? lifetime, bool factory = false) => new()
        {
            Container = container, Method = name, Service = service, Implementation = impl, Lifetime = lifetime, Factory = factory, Project = project, File = file,
            Line = inv.GetLocation().GetLineSpan().StartLinePosition.Line + 1, In = Owner(inv),
        };

        // ---- Microsoft.Extensions.DependencyInjection
        if (MsLifetimes.TryGetValue(name, out var life) && (ns.StartsWith("Microsoft.Extensions.DependencyInjection") || ns.StartsWith("Microsoft.EntityFrameworkCore")
            || recvText.Contains("services", StringComparison.OrdinalIgnoreCase) || recvText.EndsWith("Services")))
        {
            var typeofs = inv.ArgumentList.Arguments.Select(a => a.Expression).OfType<TypeOfExpressionSyntax>().Select(t => TypeName(t.Type, sm)).ToList();
            var hasFactory = inv.ArgumentList.Arguments.Any(a => a.Expression is LambdaExpressionSyntax or AnonymousMethodExpressionSyntax);
            string? service = null, impl = null;
            if (generics.Count >= 2) (service, impl) = (TypeName(generics[0], sm), TypeName(generics[1], sm));
            else if (generics.Count == 1) (service, impl) = (TypeName(generics[0], sm), hasFactory || inv.ArgumentList.Arguments.Count > 0 && name.StartsWith("Add") && name is "AddSingleton" ? null : TypeName(generics[0], sm));
            else if (typeofs.Count >= 2) (service, impl) = (typeofs[0], typeofs[1]);
            else if (typeofs.Count == 1) (service, impl) = (typeofs[0], typeofs[0]);
            if (name is "AddDbContext" or "AddDbContextPool" or "AddDbContextFactory" or "AddHostedService" or "AddHttpClient") impl ??= service;
            if (service is null) return;
            output.Add(New("ms", service, impl, life, impl is null || hasFactory && generics.Count < 2));
            return;
        }

        // ---- fluent containers: start at the root call, read the chain that wraps it
        var chain = Chain(inv);
        string? Lifetime() => chain.Select(c => ChainLifetimes.GetValueOrDefault(c.name)).FirstOrDefault(l => l is not null);

        if (name == "RegisterType" && (ns.StartsWith("Autofac") || chain.Any(c => c.name is "As" or "AsSelf" or "AsImplementedInterfaces" || c.name.StartsWith("InstancePer") || c.name == "SingleInstance")))
        {
            var impl = generics.Count == 1 ? TypeName(generics[0], sm) : TypeofArg(inv, sm);
            if (impl is null) return;
            var services = chain.Where(c => c.name == "As").SelectMany(c => c.generics.Select(g => TypeName(g, sm))).ToList();
            if (chain.Any(c => c.name == "AsImplementedInterfaces"))
                services.AddRange(Interfaces(generics.Count == 1 ? generics[0] : null, sm));
            if (services.Count == 0) services.Add(impl);
            foreach (var s in services.Distinct()) output.Add(New("autofac", s, impl, Lifetime() ?? "transient"));
            return;
        }
        if (name == "Register" && ns.StartsWith("Autofac") || name == "Register" && chain.Any(c => c.name is "As" && c.generics.Count > 0) && inv.ArgumentList.Arguments.Any(a => a.Expression is LambdaExpressionSyntax))
        {
            foreach (var s in chain.Where(c => c.name == "As").SelectMany(c => c.generics.Select(g => TypeName(g, sm))))
                output.Add(New("autofac", s, null, Lifetime() ?? "transient", true));
            return;
        }
        if (name is "RegisterType" or "RegisterSingleton" or "RegisterInstance" && (ns.StartsWith("Unity") || ns.StartsWith("Microsoft.Practices.Unity") || recvText.Contains("container", StringComparison.OrdinalIgnoreCase) || generics.Count == 2))
        {
            if (name == "RegisterInstance")
            {
                if (generics.Count >= 1) output.Add(New("unity", TypeName(generics[0], sm), null, "singleton", true));
                return;
            }
            var service = generics.Count >= 1 ? TypeName(generics[0], sm) : null;
            var impl = generics.Count >= 2 ? TypeName(generics[1], sm) : service;
            if (service is null) return;
            var lm = inv.ArgumentList.Arguments.Select(a => a.Expression).OfType<ObjectCreationExpressionSyntax>().Select(o => o.Type.ToString()).FirstOrDefault() ?? "";
            var lifetime = name == "RegisterSingleton" ? "singleton" : lm switch
            {
                var s when s.Contains("ContainerControlled") => "singleton",
                var s when s.Contains("Hierarchical") => "scoped",
                var s when s.Contains("PerRequest") => "request",
                var s when s.Contains("PerThread") => "thread",
                _ => "transient",
            };
            output.Add(New("unity", service, impl, lifetime));
            return;
        }
        if (name == "Bind" && generics.Count >= 1 && (ns.StartsWith("Ninject") || chain.Any(c => c.name is "To" or "ToSelf" or "ToMethod" or "ToConstant")))
        {
            var service = TypeName(generics[0], sm);
            var to = chain.FirstOrDefault(c => c.name is "To" or "ToSelf" or "ToMethod" or "ToConstant" or "ToProvider");
            var impl = to.name == "To" && to.generics.Count > 0 ? TypeName(to.generics[0], sm) : to.name == "ToSelf" ? service : null;
            output.Add(New("ninject", service, impl, Lifetime() ?? (to.name == "ToConstant" ? "singleton" : "transient"), impl is null));
            return;
        }
        if (name is "Register" or "RegisterSingleton" or "RegisterScoped" && generics.Count >= 1 && (ns.StartsWith("SimpleInjector") || chain.Count == 0))
        {
            var service = TypeName(generics[0], sm);
            var impl = generics.Count >= 2 ? TypeName(generics[1], sm) : inv.ArgumentList.Arguments.Any(a => a.Expression is LambdaExpressionSyntax) ? null : service;
            var arg = inv.ArgumentList.Arguments.Select(a => a.ToString()).FirstOrDefault(a => a.Contains("Lifestyle.")) ?? "";
            var lifetime = name == "RegisterSingleton" ? "singleton" : name == "RegisterScoped" ? "scoped"
                : arg.Contains("Singleton") ? "singleton" : arg.Contains("Scoped") ? "scoped" : "transient";
            output.Add(New("simpleinjector", service, impl, lifetime, impl is null));
            return;
        }
        if (name == "For" && generics.Count >= 1 && recvText.EndsWith("Component"))
        {
            var impl = chain.FirstOrDefault(c => c.name == "ImplementedBy").generics?.FirstOrDefault() is { } ib ? TypeName(ib, sm) : null;
            output.Add(New("windsor", TypeName(generics[0], sm), impl, Lifetime() ?? "singleton", impl is null));   // Windsor defaults to singleton
            return;
        }
        if (name == "For" && generics.Count >= 1 && chain.Any(c => c.name is "Use" or "Add"))
        {
            var use = chain.First(c => c.name is "Use" or "Add");
            var impl = use.generics.Count > 0 ? TypeName(use.generics[0], sm) : null;
            output.Add(New("structuremap", TypeName(generics[0], sm), impl, Lifetime() ?? "transient", impl is null));
        }
    }

    static (string? name, List<TypeSyntax> generics) NameOf(ExpressionSyntax e) => e switch
    {
        MemberAccessExpressionSyntax { Name: GenericNameSyntax g } => (g.Identifier.Text, g.TypeArgumentList.Arguments.ToList()),
        MemberAccessExpressionSyntax ma => (ma.Name.Identifier.Text, new()),
        GenericNameSyntax g => (g.Identifier.Text, g.TypeArgumentList.Arguments.ToList()),
        IdentifierNameSyntax id => (id.Identifier.Text, new()),
        _ => (null, new()),
    };

    /// <summary>The calls chained onto this one: x.RegisterType&lt;T&gt;().As&lt;I&gt;().SingleInstance() gives As, SingleInstance.</summary>
    static List<(string name, List<TypeSyntax> generics)> Chain(InvocationExpressionSyntax inv)
    {
        var list = new List<(string, List<TypeSyntax>)>();
        SyntaxNode node = inv;
        while (node.Parent is MemberAccessExpressionSyntax ma && ma.Expression == node && ma.Parent is InvocationExpressionSyntax outer)
        {
            var (n, g) = NameOf(ma);
            if (n is not null) list.Add((n, g));
            node = outer;
        }
        return list;
    }

    static string TypeName(TypeSyntax t, SemanticModel sm) =>
        sm.GetTypeInfo(t).Type is INamedTypeSymbol nt && nt.TypeKind != TypeKind.Error ? Extractor.FullName(nt) : t.ToString().Split('<')[0];

    static string? TypeofArg(InvocationExpressionSyntax inv, SemanticModel sm) =>
        inv.ArgumentList.Arguments.Select(a => a.Expression).OfType<TypeOfExpressionSyntax>().Select(t => TypeName(t.Type, sm)).FirstOrDefault();

    static IEnumerable<string> Interfaces(TypeSyntax? t, SemanticModel sm) =>
        t is not null && sm.GetTypeInfo(t).Type is INamedTypeSymbol nt ? nt.AllInterfaces.Where(i => i.Locations.Any(l => l.IsInSource)).Select(Extractor.FullName) : [];

    static string? Owner(SyntaxNode n)
    {
        var member = n.FirstAncestorOrSelf<BaseMethodDeclarationSyntax>();
        var type = n.FirstAncestorOrSelf<BaseTypeDeclarationSyntax>();
        var mname = member switch { MethodDeclarationSyntax m => m.Identifier.Text, ConstructorDeclarationSyntax => ".ctor", _ => null };
        if (type is null) return mname is null ? "(top-level)" : mname;
        return mname is null ? type.Identifier.Text : $"{type.Identifier.Text}.{mname}";
    }
}
