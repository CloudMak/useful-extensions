namespace QuizTrainer.Api.Import;

/// <summary>In-memory model of the import/export file format (one test per file, version 1).</summary>
public sealed class QuizFile
{
    public int Version { get; set; } = 1;
    public string Key { get; set; } = "";
    public string Title { get; set; } = "";
    public string Description { get; set; } = "";
    public QuizFileSettings Settings { get; set; } = new();
    public List<QuizFileQuestion> Questions { get; set; } = [];
}

public sealed class QuizFileSettings
{
    public bool ShuffleQuestions { get; set; }
    public bool ShuffleOptions { get; set; }
}

public sealed class QuizFileQuestion
{
    public string Key { get; set; } = "";
    /// <summary>"single" or "multiple".</summary>
    public string Type { get; set; } = "single";
    public string Text { get; set; } = "";
    public List<QuizFileOption> Options { get; set; } = [];
    public List<int> Correct { get; set; } = [];
    public string? Explanation { get; set; }
}

public sealed class QuizFileOption
{
    public int Number { get; set; }
    public string Text { get; set; } = "";
}

public sealed record ImportIssue(string Path, string Message)
{
    public override string ToString() => string.IsNullOrEmpty(Path) ? Message : $"{Path}: {Message}";
}

public sealed class ParseResult
{
    public QuizFile? File { get; init; }
    public List<ImportIssue> Errors { get; } = [];
    public List<ImportIssue> Warnings { get; } = [];
    public bool IsValid => Errors.Count == 0 && File is not null;
}
