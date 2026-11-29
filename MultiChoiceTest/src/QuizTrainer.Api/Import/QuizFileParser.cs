using System.Text.Json;
using System.Text.RegularExpressions;

namespace QuizTrainer.Api.Import;

/// <summary>
/// Parses and validates a test file. Any error rejects the whole file; unknown fields only produce warnings.
/// Paths look like <c>questions[3] (depend-on).correct</c> (indexes are zero-based).
/// </summary>
public static partial class QuizFileParser
{
    public const int SupportedVersion = 1;
    public const int MinOptions = 2;
    public const int MaxOptions = 10;
    public const int MaxKeyLength = 100;
    public const int MaxQuestionKeyLength = 200;
    public const int MaxTitleLength = 300;

    [GeneratedRegex("^[a-z0-9-]+$")]
    private static partial Regex TestKeyRegex();

    private static readonly HashSet<string> RootFields = ["version", "key", "title", "description", "settings", "questions"];
    private static readonly HashSet<string> SettingsFields = ["shuffleQuestions", "shuffleOptions"];
    private static readonly HashSet<string> QuestionFields = ["key", "type", "text", "options", "correct", "explanation"];
    private static readonly HashSet<string> OptionFields = ["number", "text"];

    public static bool IsValidTestKey(string? key) =>
        !string.IsNullOrEmpty(key) && key.Length <= MaxKeyLength && TestKeyRegex().IsMatch(key);

    public static ParseResult Parse(string json)
    {
        JsonDocument doc;
        try
        {
            doc = JsonDocument.Parse(json, new JsonDocumentOptions { AllowTrailingCommas = true, CommentHandling = JsonCommentHandling.Skip });
        }
        catch (JsonException ex)
        {
            var r = new ParseResult();
            r.Errors.Add(new ImportIssue("", $"invalid JSON: {ex.Message}"));
            return r;
        }

        using (doc)
        {
            return Parse(doc.RootElement);
        }
    }

    private static ParseResult Parse(JsonElement root)
    {
        var errors = new List<ImportIssue>();
        var warnings = new List<ImportIssue>();

        if (root.ValueKind != JsonValueKind.Object)
        {
            var r = new ParseResult();
            r.Errors.Add(new ImportIssue("", "the file must contain a JSON object"));
            return r;
        }

        WarnUnknown(root, RootFields, "", warnings);
        var file = new QuizFile();

        // version
        if (!root.TryGetProperty("version", out var version))
            errors.Add(new("version", "required"));
        else if (version.ValueKind != JsonValueKind.Number || !version.TryGetInt32(out var v))
            errors.Add(new("version", "must be an integer"));
        else if (v != SupportedVersion)
            errors.Add(new("version", $"unsupported version {v}, expected {SupportedVersion}"));
        else
            file.Version = v;

        // key
        var key = ReadString(root, "key", "key", required: true, errors);
        if (key is not null)
        {
            if (!IsValidTestKey(key))
                errors.Add(new("key", $"must be 1–{MaxKeyLength} characters a-z, 0-9 or '-'"));
            file.Key = key;
        }

        var title = ReadString(root, "title", "title", required: true, errors);
        if (title is not null)
        {
            if (string.IsNullOrWhiteSpace(title)) errors.Add(new("title", "must not be empty"));
            else if (title.Length > MaxTitleLength) errors.Add(new("title", $"must be at most {MaxTitleLength} characters"));
            file.Title = title;
        }

        var description = ReadString(root, "description", "description", required: true, errors);
        if (description is not null) file.Description = description;

        // settings
        if (!root.TryGetProperty("settings", out var settings))
            errors.Add(new("settings", "required"));
        else if (settings.ValueKind != JsonValueKind.Object)
            errors.Add(new("settings", "must be an object"));
        else
        {
            WarnUnknown(settings, SettingsFields, "settings", warnings);
            file.Settings.ShuffleQuestions = ReadBool(settings, "shuffleQuestions", "settings.shuffleQuestions", errors);
            file.Settings.ShuffleOptions = ReadBool(settings, "shuffleOptions", "settings.shuffleOptions", errors);
        }

        // questions
        if (!root.TryGetProperty("questions", out var questions))
            errors.Add(new("questions", "required"));
        else if (questions.ValueKind != JsonValueKind.Array)
            errors.Add(new("questions", "must be an array"));
        else
        {
            var i = 0;
            foreach (var q in questions.EnumerateArray())
            {
                var parsed = ParseQuestion(q, i, errors, warnings);
                if (parsed is not null) file.Questions.Add(parsed);
                i++;
            }
            if (i == 0) errors.Add(new("questions", "at least one question is required"));

            var seen = new HashSet<string>(StringComparer.Ordinal);
            for (var k = 0; k < file.Questions.Count; k++)
            {
                var qk = file.Questions[k].Key;
                if (qk.Length > 0 && !seen.Add(qk))
                    errors.Add(new(QuestionPath(k, qk) + ".key", "duplicate question key"));
            }
        }

        var result = new ParseResult { File = errors.Count == 0 ? file : null };
        result.Errors.AddRange(errors);
        result.Warnings.AddRange(warnings);
        return result;
    }

    private static string QuestionPath(int index, string? key) =>
        string.IsNullOrEmpty(key) ? $"questions[{index}]" : $"questions[{index}] ({key})";

    private static QuizFileQuestion? ParseQuestion(JsonElement q, int index, List<ImportIssue> errors, List<ImportIssue> warnings)
    {
        if (q.ValueKind != JsonValueKind.Object)
        {
            errors.Add(new($"questions[{index}]", "must be an object"));
            return null;
        }

        string? key = null;
        if (q.TryGetProperty("key", out var keyEl) && keyEl.ValueKind == JsonValueKind.String)
            key = keyEl.GetString();
        var path = QuestionPath(index, key);
        var errorCountBefore = errors.Count;

        WarnUnknown(q, QuestionFields, path, warnings);
        var question = new QuizFileQuestion();

        var k = ReadString(q, "key", path + ".key", required: true, errors);
        if (k is not null) question.Key = k;

        if (q.TryGetProperty("type", out var typeEl) && typeEl.ValueKind != JsonValueKind.Null)
        {
            if (typeEl.ValueKind != JsonValueKind.String)
                errors.Add(new(path + ".type", "must be a string"));
            else
                question.Type = typeEl.GetString()!;
        }

        var text = ReadString(q, "text", path + ".text", required: true, errors);
        if (text is not null) question.Text = text;

        if (q.TryGetProperty("explanation", out var expEl) && expEl.ValueKind != JsonValueKind.Null)
        {
            if (expEl.ValueKind != JsonValueKind.String)
                errors.Add(new(path + ".explanation", "must be a string"));
            else
            {
                var exp = expEl.GetString();
                question.Explanation = string.IsNullOrEmpty(exp) ? null : exp;
            }
        }

        if (!q.TryGetProperty("options", out var optionsEl))
            errors.Add(new(path + ".options", "required"));
        else if (optionsEl.ValueKind != JsonValueKind.Array)
            errors.Add(new(path + ".options", "must be an array"));
        else
        {
            var oi = 0;
            foreach (var o in optionsEl.EnumerateArray())
            {
                var opath = $"{path}.options[{oi}]";
                if (o.ValueKind != JsonValueKind.Object)
                {
                    errors.Add(new(opath, "must be an object"));
                }
                else
                {
                    WarnUnknown(o, OptionFields, opath, warnings);
                    var option = new QuizFileOption();
                    if (!o.TryGetProperty("number", out var numEl))
                        errors.Add(new(opath + ".number", "required"));
                    else if (numEl.ValueKind != JsonValueKind.Number || !numEl.TryGetInt32(out var num))
                        errors.Add(new(opath + ".number", "must be an integer"));
                    else
                        option.Number = num;
                    var otext = ReadString(o, "text", opath + ".text", required: true, errors);
                    if (otext is not null) option.Text = otext;
                    question.Options.Add(option);
                }
                oi++;
            }
        }

        if (!q.TryGetProperty("correct", out var correctEl))
            errors.Add(new(path + ".correct", "required"));
        else if (correctEl.ValueKind != JsonValueKind.Array)
            errors.Add(new(path + ".correct", "must be an array of option numbers"));
        else
        {
            foreach (var c in correctEl.EnumerateArray())
            {
                if (c.ValueKind != JsonValueKind.Number || !c.TryGetInt32(out var cn))
                    errors.Add(new(path + ".correct", "must contain only integers"));
                else
                    question.Correct.Add(cn);
            }
        }

        // Semantic rules only make sense when the structure is valid.
        if (errors.Count == errorCountBefore)
            errors.AddRange(ValidateQuestion(question, path));

        return question;
    }

    /// <summary>Semantic rules for a question; shared by the importer and the admin editor.</summary>
    public static IEnumerable<ImportIssue> ValidateQuestion(QuizFileQuestion q, string path)
    {
        if (string.IsNullOrWhiteSpace(q.Key))
            yield return new(path + ".key", "must not be empty");
        else if (q.Key.Length > MaxQuestionKeyLength)
            yield return new(path + ".key", $"must be at most {MaxQuestionKeyLength} characters");

        if (q.Type is not ("single" or "multiple"))
            yield return new(path + ".type", $"unknown type '{q.Type}', expected 'single' or 'multiple'");

        if (string.IsNullOrWhiteSpace(q.Text))
            yield return new(path + ".text", "must not be empty");

        if (q.Options.Count is < MinOptions or > MaxOptions)
            yield return new(path + ".options", $"must contain {MinOptions}–{MaxOptions} options, found {q.Options.Count}");

        var numbers = new HashSet<int>();
        for (var i = 0; i < q.Options.Count; i++)
        {
            var o = q.Options[i];
            var opath = $"{path}.options[{i}]";
            if (o.Number < 1) yield return new(opath + ".number", "must be an integer ≥ 1");
            else if (!numbers.Add(o.Number)) yield return new(opath + ".number", $"duplicate option number {o.Number}");
            if (string.IsNullOrWhiteSpace(o.Text)) yield return new(opath + ".text", "must not be empty");
        }

        var correctSeen = new HashSet<int>();
        foreach (var c in q.Correct)
        {
            if (!correctSeen.Add(c)) yield return new(path + ".correct", $"duplicate number {c}");
            else if (!numbers.Contains(c)) yield return new(path + ".correct", $"no option with number {c}");
        }

        if (q.Type == "single" && q.Correct.Count != 1)
            yield return new(path + ".correct", $"a 'single' question must have exactly one correct option, found {q.Correct.Count}");
        if (q.Type == "multiple" && q.Correct.Count < 1)
            yield return new(path + ".correct", "a 'multiple' question must have at least one correct option");
    }

    private static string? ReadString(JsonElement obj, string name, string path, bool required, List<ImportIssue> errors)
    {
        if (!obj.TryGetProperty(name, out var el) || el.ValueKind == JsonValueKind.Null)
        {
            if (required) errors.Add(new(path, "required"));
            return null;
        }
        if (el.ValueKind != JsonValueKind.String)
        {
            errors.Add(new(path, "must be a string"));
            return null;
        }
        return el.GetString();
    }

    private static bool ReadBool(JsonElement obj, string name, string path, List<ImportIssue> errors)
    {
        if (!obj.TryGetProperty(name, out var el))
        {
            errors.Add(new(path, "required"));
            return false;
        }
        if (el.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
        {
            errors.Add(new(path, "must be true or false"));
            return false;
        }
        return el.GetBoolean();
    }

    private static void WarnUnknown(JsonElement obj, HashSet<string> known, string path, List<ImportIssue> warnings)
    {
        foreach (var p in obj.EnumerateObject())
        {
            if (!known.Contains(p.Name))
                warnings.Add(new(path, $"unknown field '{p.Name}' ignored"));
        }
    }
}
