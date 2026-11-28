using System.Text.Json.Serialization;

namespace CrossPatchParser;

/// <summary>Report of one archive (pak or IoStore container), contract v2.</summary>
public sealed class ArchiveReport
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("kind")] public string Kind { get; set; } = "pak";
    [JsonPropertyName("rel_path")] public string RelPath { get; set; } = "";
    [JsonPropertyName("status")] public string Status { get; set; } = Statuses.Error;
    [JsonPropertyName("encryption_key_guid")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? EncryptionKeyGuid { get; set; }
    [JsonPropertyName("compression_methods")] public List<string> CompressionMethods { get; set; } = new();
    [JsonPropertyName("file_count")] public int FileCount { get; set; }
    [JsonPropertyName("files")] public List<string> Files { get; set; } = new();
    [JsonPropertyName("reason")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Reason { get; set; }
}

/// <summary>Top-level report written to stdout.</summary>
public sealed class ParserReport
{
    [JsonPropertyName("schema_version")] public int SchemaVersion { get; set; } = 2;
    [JsonPropertyName("parser_version")] public string ParserVersion { get; set; } = "";
    [JsonPropertyName("cue4parse_version")] public string Cue4ParseVersion { get; set; } = "";
    [JsonPropertyName("archives")] public List<ArchiveReport> Archives { get; set; } = new();
}

/// <summary>Allowed values of <see cref="ArchiveReport.Status"/>.</summary>
public static class Statuses
{
    public const string Ok = "ok";
    public const string Empty = "empty";
    public const string Encrypted = "encrypted";
    public const string UnsupportedCompression = "unsupported_compression";
    public const string IoStoreIncomplete = "iostore_incomplete";
    public const string Error = "error";
}
