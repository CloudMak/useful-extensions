using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Import;

public sealed class ImportPlan
{
    public bool IsNew { get; init; }
    /// <summary>True when title, description or settings will change (always true for a new test).</summary>
    public bool TestChanged { get; init; }
    public List<string> Created { get; } = [];
    public List<string> Updated { get; } = [];
    public List<string> Unchanged { get; } = [];
    public List<string> Removed { get; } = [];
    public bool HasChanges => IsNew || TestChanged || Created.Count + Updated.Count + Removed.Count > 0;
}

/// <summary>
/// Upsert of a parsed file into a test entity graph. Pure in-memory logic: the caller loads the test
/// (with questions and options) and saves the change tracker afterwards.
/// </summary>
public static class TestImporter
{
    public static ImportPlan Plan(Test? existing, QuizFile file)
    {
        if (existing is null)
        {
            var created = new ImportPlan { IsNew = true, TestChanged = true };
            created.Created.AddRange(file.Questions.Select(q => q.Key));
            return created;
        }

        var live = LiveOrdered(existing);
        var position = live.Select((q, i) => (q.Key, i)).ToDictionary(x => x.Key, x => x.i, StringComparer.Ordinal);
        var byKey = live.ToDictionary(q => q.Key, StringComparer.Ordinal);

        var plan = new ImportPlan
        {
            IsNew = false,
            TestChanged = existing.Title != file.Title
                          || existing.Description != file.Description
                          || existing.ShuffleQuestions != file.Settings.ShuffleQuestions
                          || existing.ShuffleOptions != file.Settings.ShuffleOptions,
        };

        var fileKeys = new HashSet<string>(StringComparer.Ordinal);
        for (var i = 0; i < file.Questions.Count; i++)
        {
            var fq = file.Questions[i];
            fileKeys.Add(fq.Key);
            if (!byKey.TryGetValue(fq.Key, out var q))
                plan.Created.Add(fq.Key);
            else if (position[fq.Key] != i || !SameContent(q, fq))
                plan.Updated.Add(fq.Key);
            else
                plan.Unchanged.Add(fq.Key);
        }

        plan.Removed.AddRange(live.Where(q => !fileKeys.Contains(q.Key)).Select(q => q.Key));
        return plan;
    }

    /// <summary>Applies the file to <paramref name="test"/> (a new or loaded entity) and returns the plan that was applied.</summary>
    public static ImportPlan Apply(Test test, QuizFile file, bool isNew, DateTimeOffset now)
    {
        var plan = Plan(isNew ? null : test, file);

        test.Key = file.Key;
        test.Title = file.Title;
        test.Description = file.Description;
        test.ShuffleQuestions = file.Settings.ShuffleQuestions;
        test.ShuffleOptions = file.Settings.ShuffleOptions;
        if (plan.HasChanges) test.UpdatedAt = now;

        var live = test.Questions.Where(q => !q.IsDeleted).ToDictionary(q => q.Key, StringComparer.Ordinal);
        var fileKeys = new HashSet<string>(StringComparer.Ordinal);

        for (var i = 0; i < file.Questions.Count; i++)
        {
            var fq = file.Questions[i];
            fileKeys.Add(fq.Key);
            if (!live.TryGetValue(fq.Key, out var q))
            {
                q = new Question { Key = fq.Key };
                test.Questions.Add(q);
            }
            q.Order = i;
            ApplyQuestion(q, fq);
        }

        foreach (var q in live.Values.Where(q => !fileKeys.Contains(q.Key)))
            q.IsDeleted = true;

        return plan;
    }

    /// <summary>Copies question content from the file model. Options are replaced entirely (matched by number to avoid key conflicts).</summary>
    public static void ApplyQuestion(Question q, QuizFileQuestion fq)
    {
        q.Type = ParseType(fq.Type);
        q.Text = fq.Text;
        q.Explanation = string.IsNullOrEmpty(fq.Explanation) ? null : fq.Explanation;

        var correct = fq.Correct.ToHashSet();
        var wanted = fq.Options.ToDictionary(o => o.Number);
        q.Options.RemoveAll(o => !wanted.ContainsKey(o.Number));
        foreach (var fo in fq.Options)
        {
            var o = q.Options.FirstOrDefault(x => x.Number == fo.Number);
            if (o is null)
            {
                o = new Option { Number = fo.Number };
                q.Options.Add(o);
            }
            o.Text = fo.Text;
            o.IsCorrect = correct.Contains(fo.Number);
        }
        q.Options.Sort((a, b) => a.Number.CompareTo(b.Number));
    }

    public static QuestionType ParseType(string type) => type == "multiple" ? QuestionType.Multiple : QuestionType.Single;
    public static string TypeName(QuestionType type) => type == QuestionType.Multiple ? "multiple" : "single";

    public static List<Question> LiveOrdered(Test test) =>
        test.Questions.Where(q => !q.IsDeleted).OrderBy(q => q.Order).ThenBy(q => q.Id).ToList();

    private static bool SameContent(Question q, QuizFileQuestion fq)
    {
        if (q.Type != ParseType(fq.Type) || q.Text != fq.Text) return false;
        if ((q.Explanation ?? "") != (fq.Explanation ?? "")) return false;

        var a = q.Options.OrderBy(o => o.Number).Select(o => (o.Number, o.Text, o.IsCorrect)).ToList();
        var correct = fq.Correct.ToHashSet();
        var b = fq.Options.OrderBy(o => o.Number).Select(o => (o.Number, o.Text, correct.Contains(o.Number))).ToList();
        return a.SequenceEqual(b);
    }
}
