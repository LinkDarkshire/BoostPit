using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.UE4.Exceptions;
using CUE4Parse.UE4.IO;
using CUE4Parse.UE4.IO.Objects;
using CUE4Parse.UE4.Pak;
using CUE4Parse.UE4.Versions;
using CUE4Parse.UE4.VirtualFileSystem;

namespace CrossPatchParser;

/// <summary>
/// Inspects every archive below a folder independently. Archives are never mounted
/// into a shared provider, so file lists are per archive. Oodle is never initialised
/// or downloaded: archives that use it are reported as unsupported_compression.
/// </summary>
public static class ArchiveInspector
{
    /// <summary>Maximum number of archives reported per run.</summary>
    public const int MaxArchives = 5000;
    /// <summary>Maximum number of file entries reported per archive.</summary>
    public const int MaxFilesPerArchive = 500_000;
    private const int MaxDepth = 16;

    private static readonly VersionContainer Versions = new(EGame.GAME_UE5_4);

    /// <summary>Enumerates archives below <paramref name="root"/> and builds a report for each.</summary>
    public static List<ArchiveReport> InspectFolder(string root)
    {
        var rootFull = Path.GetFullPath(root);
        var options = new EnumerationOptions
        {
            RecurseSubdirectories = true,
            MaxRecursionDepth = MaxDepth,
            AttributesToSkip = FileAttributes.ReparsePoint | FileAttributes.System,
            IgnoreInaccessible = true,
            MatchCasing = MatchCasing.CaseInsensitive,
        };
        var paths = new List<string>();
        paths.AddRange(Directory.EnumerateFiles(rootFull, "*.pak", options));
        paths.AddRange(Directory.EnumerateFiles(rootFull, "*.utoc", options));
        paths.Sort(StringComparer.Ordinal);

        var reports = new List<ArchiveReport>();
        foreach (var path in paths)
        {
            if (reports.Count >= MaxArchives)
            {
                reports.Add(new ArchiveReport
                {
                    Name = "<limit>", Kind = "pak", RelPath = "", Status = Statuses.Error,
                    Reason = $"more than {MaxArchives} archives; remaining ones were not inspected",
                });
                break;
            }
            reports.Add(InspectArchive(rootFull, path));
        }
        return reports;
    }

    /// <summary>Inspects one archive file; never throws, failures become an error status.</summary>
    public static ArchiveReport InspectArchive(string root, string path)
    {
        var isIo = path.EndsWith(".utoc", StringComparison.OrdinalIgnoreCase);
        var report = new ArchiveReport
        {
            Name = Path.GetFileName(path),
            Kind = isIo ? "iostore" : "pak",
            RelPath = Path.GetRelativePath(root, path).Replace('\\', '/'),
        };
        try
        {
            if (isIo) InspectIoStore(path, report);
            else InspectPak(path, report);
        }
        catch (InvalidAesKeyException ex)
        {
            report.Status = Statuses.Encrypted;
            report.Reason ??= "archive is encrypted with an unknown AES key: " + ex.Message;
        }
        catch (Exception ex) when (ex is OodleException || ex is UnknownCompressionMethodException)
        {
            report.Status = Statuses.UnsupportedCompression;
            report.Reason = "compression not available: " + ex.Message;
        }
        catch (Exception ex)
        {
            report.Status = Statuses.Error;
            report.Reason = Short(ex.GetType().Name + ": " + ex.Message);
            report.Files.Clear();
            report.FileCount = 0;
        }
        return report;
    }

    private static void InspectPak(string path, ArchiveReport report)
    {
        using var reader = new PakFileReader(path, Versions);
        report.CompressionMethods = MethodNames(reader.Info.CompressionMethods);
        if (reader.IsEncrypted && !TryZeroKey(reader, report)) return;
        if (reader.EncryptionKeyGuid != default && reader.IsEncrypted)
            report.EncryptionKeyGuid = reader.EncryptionKeyGuid.ToString();
        var files = reader.Mount(false);
        Fill(report, files.Values, files.Count);
    }

    private static void InspectIoStore(string utoc, ArchiveReport report)
    {
        var ucas = Path.ChangeExtension(utoc, ".ucas");
        if (!File.Exists(ucas))
        {
            report.Status = Statuses.IoStoreIncomplete;
            report.Reason = "matching .ucas file is missing";
            return;
        }
        using var reader = new IoStoreReader(utoc, EIoStoreTocReadOptions.ReadDirectoryIndex, Versions);
        report.CompressionMethods = MethodNames(reader.TocResource.CompressionMethods);
        if (reader.IsEncrypted && !TryZeroKey(reader, report)) return;
        if (!reader.HasDirectoryIndex)
        {
            report.Status = Statuses.IoStoreIncomplete;
            report.Reason = "container has no directory index, file names are only resolvable with global.utoc";
            return;
        }
        var files = reader.Mount(false);
        Fill(report, files.Values, files.Count);
    }

    /// <summary>Tries the all-zero key; marks the report encrypted when it does not fit.</summary>
    private static bool TryZeroKey(IAesVfsReader reader, ArchiveReport report)
    {
        if (reader.EncryptionKeyGuid != default)
            report.EncryptionKeyGuid = reader.EncryptionKeyGuid.ToString();
        var zero = new FAesKey(new byte[32]);
        if (reader.TestAesKey(zero))
        {
            reader.AesKey = zero;
            return true;
        }
        report.Status = Statuses.Encrypted;
        report.Reason = "archive is encrypted and the AES key is not available";
        return false;
    }

    private static void Fill(ArchiveReport report, IEnumerable<CUE4Parse.FileProvider.Objects.GameFile> entries, int count)
    {
        if (count > MaxFilesPerArchive)
        {
            report.Status = Statuses.Error;
            report.Reason = $"archive has more than {MaxFilesPerArchive} entries";
            return;
        }
        var methods = new SortedSet<string>(report.CompressionMethods, StringComparer.Ordinal);
        var names = new List<string>(count);
        var oodle = false;
        foreach (var e in entries)
        {
            names.Add(e.Path);
            if (e.CompressionMethod != CompressionMethod.None)
            {
                methods.Add(e.CompressionMethod.ToString());
                if (e.CompressionMethod == CompressionMethod.Oodle) oodle = true;
            }
        }
        names.Sort(StringComparer.Ordinal);
        report.Files = names;
        report.FileCount = names.Count;
        report.CompressionMethods = methods.ToList();
        if (oodle)
        {
            report.Status = Statuses.UnsupportedCompression;
            report.Reason = "entries use Oodle compression, which is not available; file names were listed but contents cannot be read";
        }
        else if (names.Count == 0)
        {
            report.Status = Statuses.Empty;
            report.Reason = "archive is readable but contains no entries";
        }
        else
        {
            report.Status = Statuses.Ok;
        }
    }

    private static List<string> MethodNames(IEnumerable<CompressionMethod>? methods) =>
        (methods ?? Enumerable.Empty<CompressionMethod>())
            .Where(m => m != CompressionMethod.None)
            .Select(m => m.ToString()).Distinct().OrderBy(s => s, StringComparer.Ordinal).ToList();

    private static string Short(string s) => s.Length <= 300 ? s : s[..300];
}
