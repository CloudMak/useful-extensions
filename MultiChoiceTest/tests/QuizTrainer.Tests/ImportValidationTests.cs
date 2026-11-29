using QuizTrainer.Api.Import;

namespace QuizTrainer.Tests;

public class ImportValidationTests
{
    internal static string Sample(string name) => File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "samples", name));

    private static string Minimal(string questionsJson, string extraRoot = "") => $$"""
        {
          "version": 1,
          "key": "test-key",
          "title": "Title",
          "description": "",
          "settings": { "shuffleQuestions": false, "shuffleOptions": true }{{extraRoot}},
          "questions": {{questionsJson}}
        }
        """;

    private const string OkQuestion = """{ "key": "q1", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [2] }""";

    [Fact]
    public void Spec_sample_is_valid()
    {
        var r = QuizFileParser.Parse(Sample("prepositions-week-1.json"));
        Assert.True(r.IsValid, string.Join("\n", r.Errors));
        Assert.Empty(r.Warnings);
        var f = r.File!;
        Assert.Equal("prepositions-week-1", f.Key);
        Assert.Equal(2, f.Questions.Count);
        Assert.Equal("multiple", f.Questions[1].Type);
        Assert.Equal([1, 3], f.Questions[1].Correct);
        Assert.True(f.Settings.ShuffleQuestions);
    }

    [Fact]
    public void Converted_english_errors_sample_is_valid()
    {
        var r = QuizFileParser.Parse(Sample("english-errors-personal.json"));
        Assert.True(r.IsValid, string.Join("\n", r.Errors));
        Assert.Equal(62, r.File!.Questions.Count);
    }

    [Fact]
    public void Type_defaults_to_single()
    {
        var r = QuizFileParser.Parse(Minimal($"[{OkQuestion}]"));
        Assert.True(r.IsValid, string.Join("\n", r.Errors));
        Assert.Equal("single", r.File!.Questions[0].Type);
        Assert.False(r.File.Settings.ShuffleQuestions);
    }

    [Fact]
    public void Error_path_contains_question_index_and_key()
    {
        var json = Minimal("""
            [
              { "key": "a", "text": "T", "options": [ { "number": 1, "text": "x" }, { "number": 2, "text": "y" } ], "correct": [1] },
              { "key": "depend-on", "text": "T", "options": [ { "number": 1, "text": "x" }, { "number": 2, "text": "y" } ], "correct": [5] }
            ]
            """);
        var r = QuizFileParser.Parse(json);
        Assert.False(r.IsValid);
        Assert.Null(r.File);
        Assert.Contains("questions[1] (depend-on).correct: no option with number 5", r.Errors.Select(e => e.ToString()));
    }

    [Theory]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 1, "text": "a" } ], "correct": [1] }""", "must contain 2–10 options")]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 1, "text": "b" } ], "correct": [1] }""", "duplicate option number 1")]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 0, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [2] }""", "must be an integer ≥ 1")]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 1, "text": "" }, { "number": 2, "text": "b" } ], "correct": [2] }""", "must not be empty")]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [1, 2] }""", "exactly one correct option")]
    [InlineData("""{ "key": "q", "type": "multiple", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [] }""", "at least one correct option")]
    [InlineData("""{ "key": "q", "type": "multiple", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [1, 1] }""", "duplicate number 1")]
    [InlineData("""{ "key": "q", "type": "essay", "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [1] }""", "unknown type 'essay'")]
    [InlineData("""{ "key": "q", "text": "  ", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [1] }""", ".text: must not be empty")]
    [InlineData("""{ "text": "T", "options": [ { "number": 1, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [1] }""", "questions[0].key: required")]
    [InlineData("""{ "key": "q", "text": "T", "options": [ { "number": 1.5, "text": "a" }, { "number": 2, "text": "b" } ], "correct": [2] }""", "must be an integer")]
    public void Invalid_questions_are_rejected(string question, string expected)
    {
        var r = QuizFileParser.Parse(Minimal($"[{question}]"));
        Assert.False(r.IsValid);
        Assert.Contains(r.Errors, e => e.ToString().Contains(expected));
    }

    [Fact]
    public void Eleven_options_are_rejected()
    {
        var options = string.Join(",", Enumerable.Range(1, 11).Select(i => $$"""{ "number": {{i}}, "text": "o{{i}}" }"""));
        var r = QuizFileParser.Parse(Minimal($$"""[{ "key": "q", "text": "T", "options": [{{options}}], "correct": [1] }]"""));
        Assert.Contains(r.Errors, e => e.Message.Contains("found 11"));
    }

    [Fact]
    public void Duplicate_question_keys_are_rejected()
    {
        var r = QuizFileParser.Parse(Minimal($"[{OkQuestion},{OkQuestion}]"));
        Assert.Contains(r.Errors, e => e.ToString() == "questions[1] (q1).key: duplicate question key");
    }

    [Theory]
    [InlineData("""{ "key": "k", "title": "t", "description": "", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "version: required")]
    [InlineData("""{ "version": 2, "key": "k", "title": "t", "description": "", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "unsupported version 2")]
    [InlineData("""{ "version": 1, "key": "Bad Key", "title": "t", "description": "", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "key: must be")]
    [InlineData("""{ "version": 1, "key": "k", "title": "", "description": "", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "title: must not be empty")]
    [InlineData("""{ "version": 1, "key": "k", "title": "t", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "description: required")]
    [InlineData("""{ "version": 1, "key": "k", "title": "t", "description": "", "questions": [] }""", "settings: required")]
    [InlineData("""{ "version": 1, "key": "k", "title": "t", "description": "", "settings": { "shuffleQuestions": "yes", "shuffleOptions": true }, "questions": [] }""", "settings.shuffleQuestions: must be true or false")]
    [InlineData("""{ "version": 1, "key": "k", "title": "t", "description": "", "settings": { "shuffleQuestions": true, "shuffleOptions": true }, "questions": [] }""", "at least one question")]
    [InlineData("""[1, 2]""", "JSON object")]
    [InlineData("""{ "version": 1, """, "invalid JSON")]
    public void Invalid_root_is_rejected(string json, string expected)
    {
        var r = QuizFileParser.Parse(json);
        Assert.False(r.IsValid);
        Assert.Contains(r.Errors, e => e.ToString().Contains(expected));
    }

    [Fact]
    public void Unknown_fields_produce_warnings_but_do_not_block()
    {
        var q = """{ "key": "q1", "text": "T", "hint": "x", "options": [ { "number": 1, "text": "a", "id": "A" }, { "number": 2, "text": "b" } ], "correct": [2] }""";
        var r = QuizFileParser.Parse(Minimal($"[{q}]", extraRoot: """, "author": "me" """));
        Assert.True(r.IsValid, string.Join("\n", r.Errors));
        var warnings = r.Warnings.Select(w => w.ToString()).ToList();
        Assert.Contains("unknown field 'author' ignored", warnings);
        Assert.Contains("questions[0] (q1): unknown field 'hint' ignored", warnings);
        Assert.Contains("questions[0] (q1).options[0]: unknown field 'id' ignored", warnings);
    }

    [Fact]
    public void All_errors_are_reported_at_once()
    {
        var json = Minimal("""
            [
              { "key": "a", "text": "", "options": [ { "number": 1, "text": "x" }, { "number": 2, "text": "y" } ], "correct": [1] },
              { "key": "b", "text": "T", "options": [ { "number": 1, "text": "x" }, { "number": 2, "text": "y" } ], "correct": [3] }
            ]
            """);
        var r = QuizFileParser.Parse(json);
        Assert.Equal(2, r.Errors.Count);
    }
}
