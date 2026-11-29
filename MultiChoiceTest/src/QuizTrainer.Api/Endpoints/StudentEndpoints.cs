using System.Security.Claims;
using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Auth;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Import;
using QuizTrainer.Api.Services;

namespace QuizTrainer.Api.Endpoints;

public static class StudentEndpoints
{
    public record GroupDto(int Id, string Title, int Order);
    public record SettingsDto(bool ShuffleQuestions, bool ShuffleOptions);
    public record OptionDto(int Number, string Text);
    public record QuestionDto(int Id, string Key, string Type, string Text, string? Explanation, List<OptionDto> Options, List<int> Correct);
    public record TestDto(int Id, int GroupId, string Key, string Title, string Description, SettingsDto Settings, int Order,
        DateTimeOffset UpdatedAt, List<QuestionDto> Questions);
    public record CatalogDto(List<GroupDto> Groups, List<TestDto> Tests, DateTimeOffset FetchedAt);

    public static TestDto ToDto(Test t) => new(
        t.Id, t.GroupId, t.Key, t.Title, t.Description, new SettingsDto(t.ShuffleQuestions, t.ShuffleOptions), t.Order, t.UpdatedAt,
        TestImporter.LiveOrdered(t).Select(q => new QuestionDto(
            q.Id, q.Key, TestImporter.TypeName(q.Type), q.Text, q.Explanation,
            q.Options.OrderBy(o => o.Number).Select(o => new OptionDto(o.Number, o.Text)).ToList(),
            q.Options.Where(o => o.IsCorrect).Select(o => o.Number).Order().ToList())).ToList());

    public static void MapStudent(this IEndpointRouteBuilder app)
    {
        var g = app.MapGroup("/api").RequireAuthorization();

        // Full content of all published tests; the client stores it in IndexedDB for offline use.
        g.MapGet("/tests", async (AppDbContext db, TimeProvider clock) =>
        {
            var tests = await db.Tests.AsNoTracking()
                .Where(t => t.IsPublished && !t.IsDeleted)
                .Include(t => t.Questions.Where(q => !q.IsDeleted)).ThenInclude(q => q.Options)
                .AsSplitQuery()
                .ToListAsync();
            var groupIds = tests.Select(t => t.GroupId).ToHashSet();
            var groups = await db.Groups.AsNoTracking().Where(gr => groupIds.Contains(gr.Id))
                .OrderBy(gr => gr.Order).ThenBy(gr => gr.Id)
                .Select(gr => new GroupDto(gr.Id, gr.Title, gr.Order)).ToListAsync();
            return new CatalogDto(groups,
                tests.Where(t => t.Questions.Count > 0).OrderBy(t => t.Order).ThenBy(t => t.Id).Select(ToDto).ToList(),
                clock.GetUtcNow());
        });

        g.MapGet("/attempts", async (ClaimsPrincipal user, AppDbContext db, AttemptService attempts) =>
        {
            var uid = user.UserId();
            // Order before projecting: EF cannot translate ordering on a record constructor.
            return await attempts.Summaries(db.Attempts.AsNoTracking().Where(a => a.UserId == uid)
                .OrderByDescending(a => a.FinishedAt).Take(1000)).ToListAsync();
        });

        g.MapGet("/attempts/{id:guid}", async (Guid id, ClaimsPrincipal user, AttemptService attempts) =>
            await attempts.DetailAsync(id, user.UserId()) is { } d ? Results.Ok(d) : Api.NotFound());

        // Idempotent: re-sending the same attempt id returns the stored attempt.
        g.MapPost("/attempts", async (AttemptSubmitDto dto, ClaimsPrincipal user, AttemptService attempts) =>
        {
            var r = await attempts.SubmitAsync(user.UserId(), dto);
            return r.Status switch
            {
                SubmitStatus.Created => Results.Ok(new { id = r.Attempt!.Id, status = "created", scorePercent = r.Attempt.ScorePercent }),
                SubmitStatus.AlreadyExists => Results.Ok(new { id = r.Attempt!.Id, status = "exists", scorePercent = r.Attempt.ScorePercent }),
                SubmitStatus.Conflict => Api.Conflict("conflict", r.Message!),
                SubmitStatus.TestNotFound => Api.Error(422, "test_not_found", r.Message!),
                _ => Api.BadRequest("validation", r.Message ?? "invalid attempt"),
            };
        });
    }
}
