namespace DevAtlas.Analyzer;

// The JSON contract ("devatlas.codemodel/1"). Names are written in snake_case.
// It carries names, signatures, locations, links and short SQL-like strings only: never method bodies.

public sealed class CodeModel
{
    public string Schema { get; set; } = "devatlas.codemodel/1";
    public ToolInfo Tool { get; set; } = new();
    public string GeneratedAt { get; set; } = DateTime.UtcNow.ToString("o");
    public SourceInfo Source { get; set; } = new();
    public List<ProjectInfo> Projects { get; set; } = new();
    public List<TypeModel> Types { get; set; } = new();
    public List<DiRegistration> Di { get; set; } = new();
    public List<EntryPoint> EntryPoints { get; set; } = new();
    public ModelStats Stats { get; set; } = new();
    public List<string> Warnings { get; set; } = new();
}

public sealed class ToolInfo
{
    public string Name { get; set; } = "devatlas-analyzer";
    public string Version { get; set; } = typeof(ToolInfo).Assembly.GetName().Version?.ToString(3) ?? "1.0.0";
    public string Roslyn { get; set; } = typeof(Microsoft.CodeAnalysis.Compilation).Assembly.GetName().Version?.ToString() ?? "";
}

public sealed class SourceInfo
{
    public string Kind { get; set; } = "folder";          // sln | slnx | csproj | folder
    public string Name { get; set; } = "";                // file or folder name only, never an absolute path
    public List<string> Solutions { get; set; } = new();  // relative paths
}

public sealed class ProjectInfo
{
    public string Name { get; set; } = "";
    public string? Path { get; set; }                     // relative .csproj path
    public string Load { get; set; } = "msbuild";         // msbuild | source-only
    public string? LoadNote { get; set; }
    public bool SdkStyle { get; set; }
    public List<string> TargetFrameworks { get; set; } = new();
    public string? OutputKind { get; set; }
    public string? ProjectSdk { get; set; }               // Microsoft.NET.Sdk.Web etc.
    public List<string> ProjectReferences { get; set; } = new();
    public List<PackageRef> Packages { get; set; } = new();
    public List<string> AssemblyReferences { get; set; } = new();
    public int Documents { get; set; }
    public int Errors { get; set; }                       // compiler errors (missing references show up here)
    public int UnresolvedTypeErrors { get; set; }         // CS0246 / CS0234: usually missing packages or framework assemblies
    public Dictionary<string, int> NamespacesUsed { get; set; } = new();  // using directives, for migration readiness
}

public sealed record PackageRef(string Name, string? Version, string Source);

public sealed class TypeModel
{
    public string Kind { get; set; } = "class";
    public string Name { get; set; } = "";
    public string Namespace { get; set; } = "";
    public string FullName { get; set; } = "";
    public string Symbol { get; set; } = "";
    public string Project { get; set; } = "";
    public string File { get; set; } = "";
    public List<string> Files { get; set; } = new();
    public int Line { get; set; }
    public int EndLine { get; set; }
    public List<string> Bases { get; set; } = new();
    public List<string> BaseIds { get; set; } = new();     // full names of base class and interfaces declared in this source
    public List<string> AllBases { get; set; } = new();    // every base class / interface, including framework ones
    public List<AttributeModel> Attributes { get; set; } = new();
    public List<string> Modifiers { get; set; } = new();
    public List<string> Usings { get; set; } = new();
    public string? Outer { get; set; }
    public List<string> TypeParameters { get; set; } = new();
    public Dictionary<string, string> Fields { get; set; } = new();
    public List<ParamModel> PrimaryParams { get; set; } = new();
    public List<MemberModel> Members { get; set; } = new();
}

public sealed record AttributeModel(string Name, List<string> Args, string? FullName, string Text);
public sealed record ParamModel(string Name, string Type, string? TypeId, List<AttributeModel>? Attributes = null);

public sealed class MemberModel
{
    public string Kind { get; set; } = "method";
    public string Name { get; set; } = "";
    public string Symbol { get; set; } = "";
    public string? ReturnType { get; set; }
    public string? Type { get; set; }
    public List<ParamModel> Params { get; set; } = new();
    public List<string> Modifiers { get; set; } = new();
    public List<AttributeModel> Attributes { get; set; } = new();
    public List<string>? Accessors { get; set; }
    public string File { get; set; } = "";
    public int Line { get; set; }
    public int EndLine { get; set; }
    public string? Implements { get; set; }               // interface member this implements (symbol id), if any
    public string? Overrides { get; set; }
    public Facts? Facts { get; set; }
}

public sealed class Facts
{
    public List<CallModel> Calls { get; set; } = new();
    public List<NewModel> News { get; set; } = new();
    public List<DataModel> Data { get; set; } = new();
    public List<StringModel> Strings { get; set; } = new();   // SQL-looking string literals only
    public Dictionary<string, string> Locals { get; set; } = new();
}

public sealed class CallModel
{
    public string Name { get; set; } = "";
    public string RecvKind { get; set; } = "none";        // none | this | base | ident | other
    public string Recv { get; set; } = "";
    public List<string?> Strings { get; set; } = new();
    public int Argc { get; set; }
    public int Line { get; set; }
    public string? Target { get; set; }                   // documentation comment id of the resolved method
    public string? TargetName { get; set; }               // Type.Method for display, also for framework calls
    public string? TargetType { get; set; }               // full name of the containing type
    public bool InSource { get; set; }
    public List<string>? Candidates { get; set; }         // when overload resolution failed
    public string Kind { get; set; } = "call";            // call | ref (method group)
}

public sealed record NewModel(string Type, int Line, string? Target, string? TypeId);
public sealed record DataModel(string Kind, string Target, string Via, int Line);
public sealed record StringModel(string Text, int Line);

public sealed class DiRegistration
{
    public string Container { get; set; } = "ms";          // ms | autofac | unity | ninject | simpleinjector | windsor | structuremap
    public string Method { get; set; } = "";
    public string? Service { get; set; }                   // full name
    public string? Implementation { get; set; }
    public string? Lifetime { get; set; }                  // singleton | scoped | transient | request | thread | unknown
    public bool Factory { get; set; }
    public string Project { get; set; } = "";
    public string File { get; set; } = "";
    public int Line { get; set; }
    public string? In { get; set; }                        // member that registers it
}

public sealed record EntryPoint(string Kind, string Id, string Label, string File, int Line, string Project);

public sealed class ModelStats
{
    public int Projects { get; set; }
    public int ProjectsMsbuild { get; set; }
    public int ProjectsSourceOnly { get; set; }
    public int Files { get; set; }
    public int Types { get; set; }
    public int Methods { get; set; }
    public int Calls { get; set; }
    public int CallsInSource { get; set; }
    public int CallsExternal { get; set; }
    public int CallsUnresolved { get; set; }
    public int DiRegistrations { get; set; }
    public double Seconds { get; set; }
}
