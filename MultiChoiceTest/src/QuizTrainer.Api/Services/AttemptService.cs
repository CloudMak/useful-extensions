using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Services;

public record AttemptSubmitDto(
    Guid Id,
    int TestId,
    string? TestTitle,
    bool ShuffleQuestions,
    bool ShuffleOptions,
    string? FeedbackMode,
    DateTimeOffset StartedAt,
    DateTimeOffset FinishedAt,
    List<AttemptAnswer>? Answers);

public record AttemptSummaryDto(
    Guid Id,
    int TestId,
    string TestTitle,
    string FeedbackMode,
    bool ShuffleQuestions,
    bool ShuffleOptions,
    DateTimeOffset StartedAt,
    DateTimeOffset FinishedAt,
    int Correct,
    int Total,
    int ScorePercent,
    Guid UserId,
    string? UserEmail,
    string? UserName);

public record AttemptDetailDto(AttemptSummaryDto Summary, List<AttemptAnswer> Answers);

public enum SubmitStatus { Created, AlreadyExists, Conflict, TestNotFound, Invalid }

public record SubmitResult(SubmitStatus Status, Attempt? Attempt = null, string? Message = null);

/// <summary>Stores finished attempts. Submissions are idempotent by the client-generated attempt id.</summary>
public class AttemptService(AppDbContext db, TimeProvider clock)
{
    public const int MaxAnswers = 2000;

    public static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    public static string ModeName(FeedbackMode m) => m == FeedbackMode.AtTheEnd ? "end" : "immediate";
    public static FeedbackMode ParseMode(string? s) => s == "end" ? FeedbackMode.AtTheEnd : FeedbackMode.Immediate;

    public async Task<SubmitResult> SubmitAsync(Guid userId, AttemptSubmitDto dto)
    {
        if (dto.Id == Guid.Empty) return new(SubmitStatus.Invalid, Message: "id is required");
        var answers = dto.Answers ?? [];
        if (answers.Count == 0) return new(SubmitStatus.Invalid, Message: "answers are required");
        if (answers.Count > MaxAnswers) return new(SubmitStatus.Invalid, Message: "too many answers");

        var existing = await db.Attempts.FirstOrDefaultAsync(a => a.Id == dto.Id);
        if (existing is not null)
        {
            return existing.UserId == userId
                ? new(SubmitStatus.AlreadyExists, existing)
                : new(SubmitStatus.Conflict, Message: "attempt id belongs to another user");
        }

        // Accept attempts for tests that were unpublished or deleted while the student was offline.
        var test = await db.Tests.FirstOrDefaultAsync(t => t.Id == dto.TestId);
        if (test is null) return new(SubmitStatus.TestNotFound, Message: "test not found");

        // The server recomputes correctness and the score so that stored numbers are always consistent.
        foreach (var a in answers)
        {
            a.Selected = (a.Selected ?? []).Distinct().Order().ToList();
            a.Correct = (a.Correct ?? []).Distinct().Order().ToList();
            a.Options ??= [];
            a.IsCorrect = Scoring.IsCorrect(a.Selected, a.Correct, a.ShownAnswer);
        }
        var correct = answers.Count(a => a.IsCorrect);

        var finished = dto.FinishedAt == default ? clock.GetUtcNow() : dto.FinishedAt;
        var attempt = new Attempt
        {
            Id = dto.Id,
            UserId = userId,
            TestId = test.Id,
            TestTitle = string.IsNullOrWhiteSpace(dto.TestTitle) ? test.Title : dto.TestTitle.Trim(),
            ShuffleQuestions = dto.ShuffleQuestions,
            ShuffleOptions = dto.ShuffleOptions,
            FeedbackMode = ParseMode(dto.FeedbackMode),
            StartedAt = dto.StartedAt == default ? finished : dto.StartedAt,
            FinishedAt = finished,
            ReceivedAt = clock.GetUtcNow(),
            Correct = correct,
            Total = answers.Count,
            ScorePercent = Scoring.Percent(correct, answers.Count),
            AnswersJson = JsonSerializer.Serialize(answers, Json),
        };
        if (attempt.TestTitle.Length > 300) attempt.TestTitle = attempt.TestTitle[..300];

        db.Attempts.Add(attempt);
        try
        {
            await db.SaveChangesAsync();
        }
        catch (DbUpdateException)
        {
            // Two concurrent submissions of the same attempt: the first one won.
            db.ChangeTracker.Clear();
            var again = await db.Attempts.AsNoTracking().FirstOrDefaultAsync(a => a.Id == dto.Id);
            if (again is not null && again.UserId == userId) return new(SubmitStatus.AlreadyExists, again);
            throw;
        }
        return new(SubmitStatus.Created, attempt);
    }

    public IQueryable<AttemptSummaryDto> Summaries(IQueryable<Attempt> q) =>
        q.Select(a => new AttemptSummaryDto(
            a.Id, a.TestId, a.TestTitle,
            a.FeedbackMode == FeedbackMode.AtTheEnd ? "end" : "immediate",
            a.ShuffleQuestions, a.ShuffleOptions, a.StartedAt, a.FinishedAt,
            a.Correct, a.Total, a.ScorePercent, a.UserId, a.User.Email, a.User.DisplayName));

    public async Task<AttemptDetailDto?> DetailAsync(Guid id, Guid? userId)
    {
        var q = db.Attempts.AsNoTracking().Where(a => a.Id == id);
        if (userId is not null) q = q.Where(a => a.UserId == userId);
        var summary = await Summaries(q).FirstOrDefaultAsync();
        if (summary is null) return null;
        var json = await q.Select(a => a.AnswersJson).FirstAsync();
        return new AttemptDetailDto(summary, JsonSerializer.Deserialize<List<AttemptAnswer>>(json, Json) ?? []);
    }
}
