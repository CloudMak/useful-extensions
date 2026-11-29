namespace QuizTrainer.Api.Domain;

public static class Scoring
{
    /// <summary>
    /// All-or-nothing: a question is correct only if the selected option numbers exactly match the correct ones.
    /// Using "Show answer" always makes the question wrong.
    /// </summary>
    public static bool IsCorrect(IEnumerable<int> selected, IEnumerable<int> correct, bool shownAnswer = false)
    {
        if (shownAnswer) return false;
        var s = selected.ToHashSet();
        var c = correct.ToHashSet();
        return c.Count > 0 && s.SetEquals(c);
    }

    public static int Percent(int correct, int total) =>
        total <= 0 ? 0 : (int)Math.Round(100.0 * correct / total, MidpointRounding.AwayFromZero);
}
