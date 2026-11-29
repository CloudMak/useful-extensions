using System.IO.Compression;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.Unicode;
using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Import;

public static class TestExporter
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        // Keep Cyrillic and typographic characters readable in the exported file.
        Encoder = JavaScriptEncoder.Create(UnicodeRanges.All),
    };

    public static QuizFile ToFile(Test test) => new()
    {
        Version = QuizFileParser.SupportedVersion,
        Key = test.Key,
        Title = test.Title,
        Description = test.Description,
        Settings = new QuizFileSettings
        {
            ShuffleQuestions = test.ShuffleQuestions,
            ShuffleOptions = test.ShuffleOptions,
        },
        Questions = TestImporter.LiveOrdered(test).Select(q => new QuizFileQuestion
        {
            Key = q.Key,
            Type = TestImporter.TypeName(q.Type),
            Text = q.Text,
            Options = q.Options.OrderBy(o => o.Number).Select(o => new QuizFileOption { Number = o.Number, Text = o.Text }).ToList(),
            Correct = q.Options.Where(o => o.IsCorrect).Select(o => o.Number).Order().ToList(),
            Explanation = string.IsNullOrEmpty(q.Explanation) ? null : q.Explanation,
        }).ToList(),
    };

    public static string ToJson(Test test) => JsonSerializer.Serialize(ToFile(test), JsonOptions);

    public static string FileName(Test test) => $"{test.Key}.json";

    /// <summary>ZIP with one file per test; <paramref name="folderOf"/> optionally returns a folder per test (e.g. the group).</summary>
    public static byte[] ToZip(IEnumerable<Test> tests, Func<Test, string?>? folderOf = null)
    {
        using var ms = new MemoryStream();
        using (var zip = new ZipArchive(ms, ZipArchiveMode.Create, leaveOpen: true))
        {
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var t in tests)
            {
                var folder = folderOf?.Invoke(t);
                var name = string.IsNullOrEmpty(folder) ? FileName(t) : $"{SafeName(folder)}/{FileName(t)}";
                var unique = name;
                for (var i = 2; !used.Add(unique); i++) unique = name.Replace(".json", $"-{i}.json");
                var entry = zip.CreateEntry(unique, CompressionLevel.Optimal);
                using var w = new StreamWriter(entry.Open(), new UTF8Encoding(false));
                w.Write(ToJson(t));
            }
        }
        return ms.ToArray();
    }

    public static string SafeName(string s)
    {
        var invalid = Path.GetInvalidFileNameChars().Concat(['/', '\\', ':']).ToHashSet();
        var cleaned = new string(s.Select(c => invalid.Contains(c) ? '_' : c).ToArray()).Trim();
        return cleaned.Length == 0 ? "group" : cleaned;
    }
}
