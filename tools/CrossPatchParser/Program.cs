using System.Reflection;
using System.Text;
using System.Text.Json;
using CUE4Parse.FileProvider;

namespace CrossPatchParser;

/// <summary>Entry point: prints a per-archive report (contract v2) as JSON.</summary>
public static class Program
{
    /// <summary>Exit code: all archives ok or empty.</summary>
    public const int ExitOk = 0;
    /// <summary>Exit code: fatal error.</summary>
    public const int ExitFatal = 1;
    /// <summary>Exit code: at least one archive could not be read.</summary>
    public const int ExitPartial = 2;

    /// <summary>Parses the command line by hand (no response files) and runs the inspection.</summary>
    public static int Main(string[] args)
    {
        // Legacy options of the v1 contract take a value and are ignored.
        string? path = null, output = null;
        for (var i = 0; i < args.Length; i++)
        {
            var a = args[i];
            if (a is "--help" or "-h" or "-?")
            {
                Console.WriteLine("CrossPatchParser --path <folder> [--output <file>]\nLists the files of every .pak/.utoc archive below <folder> as JSON (schema_version 2).\nExit codes: 0 all readable, 2 some archives unreadable, 1 fatal error.");
                return ExitOk;
            }
            if (a is "--path" or "--output" or "--mod-name" or "--mod-author" or "--mod-version" or "--mount-point")
            {
                if (i + 1 >= args.Length) return Fatal($"missing value for {a}");
                var v = args[++i];
                if (a == "--path") path = v;
                else if (a == "--output") output = v;
            }
            else return Fatal($"unknown argument: {a}");
        }
        if (string.IsNullOrEmpty(path)) return Fatal("--path is required");
        if (!Directory.Exists(path)) return Fatal($"path does not exist: {path}");

        try
        {
            var report = BuildReport(path);
            var json = JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = false });
            if (output != null) File.WriteAllText(output, json, new UTF8Encoding(false));
            else
            {
                using var stdout = Console.OpenStandardOutput();
                var bytes = new UTF8Encoding(false).GetBytes(json + "\n");
                stdout.Write(bytes, 0, bytes.Length);
            }
            return report.Archives.All(a => a.Status is Statuses.Ok or Statuses.Empty) ? ExitOk : ExitPartial;
        }
        catch (Exception ex)
        {
            return Fatal(ex.GetType().Name + ": " + ex.Message);
        }
    }

    /// <summary>Builds the complete report for a folder.</summary>
    public static ParserReport BuildReport(string path) => new()
    {
        ParserVersion = VersionOf(typeof(Program).Assembly),
        Cue4ParseVersion = VersionOf(typeof(DefaultFileProvider).Assembly),
        Archives = ArchiveInspector.InspectFolder(path),
    };

    private static string VersionOf(Assembly asm)
    {
        var v = asm.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion
                ?? asm.GetName().Version?.ToString() ?? "unknown";
        var plus = v.IndexOf('+');
        return plus > 0 ? v[..plus] : v;
    }

    private static int Fatal(string message)
    {
        Console.Error.WriteLine("Error: " + message);
        return ExitFatal;
    }
}
