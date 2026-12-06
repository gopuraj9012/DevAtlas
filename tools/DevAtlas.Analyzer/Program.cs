using System.Diagnostics;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace DevAtlas.Analyzer;

/// <summary>
/// devatlas-analyzer: reads a .NET solution the way the compiler does (Roslyn + MSBuild) and writes a DevAtlas code model.
/// Runs locally. It reads source but never copies method bodies into the output and never sends anything over the network.
/// </summary>
public static class Program
{
    const string Usage = """
        devatlas-analyzer <path> [-o model.json] [--restore] [--source-only] [--max-files N] [--quiet]

          <path>         a .sln, .slnx or .csproj file, or a folder (the first solution found is used,
                         otherwise every .csproj, otherwise every .cs file)
          -o, --out      write the model here (default: stdout)
          --restore      run "dotnet restore" first so NuGet types resolve (downloads packages; SDK-style projects)
          --source-only  skip MSBuild and parse the .cs files with Roslyn only (no project references or packages)
          --max-files N  stop after N source files (default 20000)
          --quiet        no progress on stderr
        """;

    public static async Task<int> Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "fix") return Fixes.Run(args);   // code fixes for a migration branch (see Fixes.cs)
        if (args.Length > 0 && args[0] == "convert") return Convert.Run(args);   // .NET 10 rewrites for src.net10 (see Convert.cs)
        string? input = null, output = null;
        bool sourceOnly = false, quiet = false, restore = false;
        int maxFiles = 20000;
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "-o" or "--out" when i + 1 < args.Length: output = args[++i]; break;
                case "--source-only": sourceOnly = true; break;
                case "--restore": restore = true; break;
                case "--quiet": quiet = true; break;
                case "--max-files" when i + 1 < args.Length && int.TryParse(args[i + 1], out var n): maxFiles = n; i++; break;
                case "-h" or "--help": Console.WriteLine(Usage); return 0;
                default:
                    if (input is null && !args[i].StartsWith('-')) input = args[i];
                    else { Console.Error.WriteLine($"Unknown argument: {args[i]}\n{Usage}"); return 2; }
                    break;
            }
        }
        if (input is null) { Console.Error.WriteLine(Usage); return 2; }
        input = Path.GetFullPath(input);
        if (!File.Exists(input) && !Directory.Exists(input)) { Console.Error.WriteLine($"Not found: {input}"); return 2; }

        var log = new Action<string>(m => { if (!quiet) Console.Error.WriteLine(m); });
        var sw = Stopwatch.StartNew();
        CodeModel model;
        try
        {
            model = await new Loader(input, sourceOnly, maxFiles, log) { Restore = restore }.RunAsync();
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Analysis failed: {ex.Message}");
            return 1;
        }
        model.Stats.Seconds = Math.Round(sw.Elapsed.TotalSeconds, 1);

        var json = JsonSerializer.Serialize(model, new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
            DictionaryKeyPolicy = null,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        });
        if (output is null) Console.Out.Write(json);
        else await File.WriteAllTextAsync(output, json);
        log($"Done in {model.Stats.Seconds}s: {model.Stats.Projects} projects ({model.Stats.ProjectsMsbuild} via MSBuild), {model.Stats.Types} types, "
            + $"{model.Stats.Methods} methods, {model.Stats.CallsInSource} in-source calls, {model.Stats.DiRegistrations} DI registrations.");
        return 0;
    }
}
