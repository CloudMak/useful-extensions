using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Import;

namespace QuizTrainer.Tests;

public class ImportUpsertTests
{
    private static readonly DateTimeOffset Now = new(2026, 1, 1, 0, 0, 0, TimeSpan.Zero);

    private static QuizFile Parse(string json)
    {
        var r = QuizFileParser.Parse(json);
        Assert.True(r.IsValid, string.Join("\n", r.Errors));
        return r.File!;
    }

    private static QuizFile SpecSample() => Parse(ImportValidationTests.Sample("prepositions-week-1.json"));

    /// <summary>Imports into a fresh test and assigns fake ids as the database would.</summary>
    private static Test ImportNew(QuizFile file)
    {
        var test = new Test { Id = 1, GroupId = 1 };
        var plan = TestImporter.Apply(test, file, isNew: true, Now);
        Assert.True(plan.IsNew);
        var id = 100;
        foreach (var q in test.Questions) q.Id = id++;
        return test;
    }

    [Fact]
    public void New_import_creates_test_with_questions_in_file_order()
    {
        var test = ImportNew(SpecSample());
        Assert.Equal("prepositions-week-1", test.Key);
        Assert.Equal("Prepositions: Week 1", test.Title);
        Assert.True(test.ShuffleQuestions);
        Assert.Equal(["depend-on", "since-for"], test.Questions.OrderBy(q => q.Order).Select(q => q.Key));
        var since = test.Questions.Single(q => q.Key == "since-for");
        Assert.Equal(QuestionType.Multiple, since.Type);
        Assert.Equal([1, 3], since.Options.Where(o => o.IsCorrect).Select(o => o.Number));
        Assert.Equal("since/for require Present Perfect.", since.Explanation);
    }

    [Fact]
    public void Plan_for_new_test_lists_all_questions_as_created()
    {
        var plan = TestImporter.Plan(null, SpecSample());
        Assert.True(plan.IsNew);
        Assert.Equal(["depend-on", "since-for"], plan.Created);
        Assert.Empty(plan.Updated);
        Assert.Empty(plan.Removed);
    }

    [Fact]
    public void Reimport_of_same_file_changes_nothing()
    {
        var test = ImportNew(SpecSample());
        var plan = TestImporter.Plan(test, SpecSample());
        Assert.False(plan.HasChanges);
        Assert.Equal(2, plan.Unchanged.Count);
    }

    [Fact]
    public void Reimport_updates_adds_removes_and_reorders()
    {
        var test = ImportNew(SpecSample());
        var dependId = test.Questions.Single(q => q.Key == "depend-on").Id;

        var modified = Parse("""
            {
              "version": 1, "key": "prepositions-week-1", "title": "Prepositions: Week 1 (v2)", "description": "new",
              "settings": { "shuffleQuestions": false, "shuffleOptions": true },
              "questions": [
                { "key": "new-one", "text": "New?", "options": [ { "number": 1, "text": "yes" }, { "number": 2, "text": "no" } ], "correct": [1] },
                { "key": "depend-on", "text": "It depends ___ the weather.",
                  "options": [ { "number": 1, "text": "on" }, { "number": 4, "text": "upon" } ], "correct": [1, 4], "type": "multiple" }
              ]
            }
            """);

        var plan = TestImporter.Plan(test, modified);
        Assert.False(plan.IsNew);
        Assert.True(plan.TestChanged);
        Assert.Equal(["new-one"], plan.Created);
        Assert.Equal(["depend-on"], plan.Updated);
        Assert.Equal(["since-for"], plan.Removed);

        TestImporter.Apply(test, modified, isNew: false, Now);

        Assert.Equal("Prepositions: Week 1 (v2)", test.Title);
        Assert.Equal("new", test.Description);
        Assert.False(test.ShuffleQuestions);

        var live = TestImporter.LiveOrdered(test);
        Assert.Equal(["new-one", "depend-on"], live.Select(q => q.Key));

        var depend = live.Single(q => q.Key == "depend-on");
        Assert.Equal(dependId, depend.Id); // matched by key, not recreated
        Assert.Equal(QuestionType.Multiple, depend.Type);
        Assert.Equal([1, 4], depend.Options.Select(o => o.Number)); // options replaced entirely
        Assert.All(depend.Options, o => Assert.True(o.IsCorrect));
        Assert.Null(depend.Explanation);

        var removed = test.Questions.Single(q => q.Key == "since-for");
        Assert.True(removed.IsDeleted); // soft delete keeps history
    }

    [Fact]
    public void Order_change_alone_counts_as_update()
    {
        var test = ImportNew(SpecSample());
        var file = SpecSample();
        file.Questions.Reverse();
        var plan = TestImporter.Plan(test, file);
        Assert.Equal(2, plan.Updated.Count);
        Assert.False(plan.TestChanged);
    }

    [Fact]
    public void Export_then_import_is_lossless()
    {
        var test = ImportNew(SpecSample());
        var exported = TestExporter.ToJson(test);
        var reparsed = Parse(exported);

        Assert.False(TestImporter.Plan(test, reparsed).HasChanges);
        Assert.Equal(TestExporter.ToJson(test), TestExporter.ToJson(ImportNew(reparsed)));
    }

    [Fact]
    public void Export_contains_spec_fields()
    {
        var json = TestExporter.ToJson(ImportNew(SpecSample()));
        Assert.Contains("\"version\": 1", json);
        Assert.Contains("\"key\": \"depend-on\"", json);
        Assert.Contains("\"correct\": [", json);
        Assert.Contains("depend on — always with on", json); // no \u escaping of the dash
        Assert.DoesNotContain("isCorrect", json);
    }

    [Fact]
    public void Exported_sample_equals_original_semantically()
    {
        var original = SpecSample();
        var exported = Parse(TestExporter.ToJson(ImportNew(original)));
        Assert.Equal(original.Key, exported.Key);
        Assert.Equal(original.Description, exported.Description);
        Assert.Equal(original.Questions.Select(q => (q.Key, q.Type, q.Text, q.Explanation, string.Join(",", q.Correct))),
            exported.Questions.Select(q => (q.Key, q.Type, q.Text, q.Explanation, string.Join(",", q.Correct))));
    }

    [Fact]
    public void Soft_deleted_question_with_same_key_is_not_reused()
    {
        var test = ImportNew(SpecSample());
        var withoutSince = SpecSample();
        withoutSince.Questions.RemoveAll(q => q.Key == "since-for");
        TestImporter.Apply(test, withoutSince, false, Now);

        var plan = TestImporter.Apply(test, SpecSample(), false, Now);
        Assert.Equal(["since-for"], plan.Created);
        Assert.Equal(2, test.Questions.Count(q => q.Key == "since-for")); // one deleted, one live
        Assert.Single(test.Questions, q => q.Key == "since-for" && !q.IsDeleted);
    }
}
