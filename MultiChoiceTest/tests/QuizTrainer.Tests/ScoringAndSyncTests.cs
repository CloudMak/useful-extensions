using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Services;

namespace QuizTrainer.Tests;

public class ScoringTests
{
    [Theory]
    [InlineData(new[] { 1 }, new[] { 1 }, false, true)]
    [InlineData(new[] { 2 }, new[] { 1 }, false, false)]
    [InlineData(new int[0], new[] { 1 }, false, false)]
    [InlineData(new[] { 1, 3 }, new[] { 3, 1 }, false, true)]
    [InlineData(new[] { 1 }, new[] { 1, 3 }, false, false)] // partial selection is wrong
    [InlineData(new[] { 1, 2, 3 }, new[] { 1, 3 }, false, false)] // extra selection is wrong
    [InlineData(new[] { 1 }, new[] { 1 }, true, false)] // Show answer always counts as wrong
    public void All_or_nothing(int[] selected, int[] correct, bool shown, bool expected) =>
        Assert.Equal(expected, Scoring.IsCorrect(selected, correct, shown));

    [Theory]
    [InlineData(0, 0, 0)]
    [InlineData(1, 3, 33)]
    [InlineData(2, 3, 67)]
    [InlineData(1, 2, 50)]
    [InlineData(1, 8, 13)] // 12.5 rounds away from zero
    [InlineData(10, 10, 100)]
    public void Percent(int correct, int total, int expected) => Assert.Equal(expected, Scoring.Percent(correct, total));
}

public class AttemptSyncTests
{
    private static readonly Guid Alice = Guid.NewGuid();
    private static readonly Guid Bob = Guid.NewGuid();

    private static AppDbContext NewDb()
    {
        var db = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseInMemoryDatabase(Guid.NewGuid().ToString()).Options);
        db.Users.AddRange(new ApplicationUser { Id = Alice, Email = "a@x" }, new ApplicationUser { Id = Bob, Email = "b@x" });
        var group = new Group { Id = 1, Title = "G" };
        db.Groups.Add(group);
        db.Tests.Add(new Test { Id = 7, GroupId = 1, Group = group, Key = "t", Title = "Test 7", IsPublished = true });
        db.SaveChanges();
        return db;
    }

    private static AttemptSubmitDto Dto(Guid id, int testId = 7, params AttemptAnswer[] answers) => new(
        id, testId, "Test 7", true, false, "end",
        new DateTimeOffset(2026, 1, 1, 10, 0, 0, TimeSpan.Zero), new DateTimeOffset(2026, 1, 1, 10, 5, 0, TimeSpan.Zero),
        answers.Length > 0 ? answers.ToList() :
        [
            new AttemptAnswer { QuestionId = 1, QuestionKey = "a", Selected = [1], Correct = [1], IsCorrect = false },
            new AttemptAnswer { QuestionId = 2, QuestionKey = "b", Selected = [3, 1], Correct = [1, 3] },
            new AttemptAnswer { QuestionId = 3, QuestionKey = "c", Selected = [2], Correct = [2], ShownAnswer = true, IsCorrect = true },
        ]);

    [Fact]
    public async Task Server_recomputes_score()
    {
        using var db = NewDb();
        var svc = new AttemptService(db, TimeProvider.System);
        var r = await svc.SubmitAsync(Alice, Dto(Guid.NewGuid()));
        Assert.Equal(SubmitStatus.Created, r.Status);
        Assert.Equal(2, r.Attempt!.Correct);
        Assert.Equal(3, r.Attempt.Total);
        Assert.Equal(67, r.Attempt.ScorePercent);
        Assert.Equal(FeedbackMode.AtTheEnd, r.Attempt.FeedbackMode);

        var detail = await svc.DetailAsync(r.Attempt.Id, Alice);
        Assert.NotNull(detail);
        Assert.Equal([true, true, false], detail.Answers.Select(a => a.IsCorrect));
        Assert.Equal([1, 3], detail.Answers[1].Selected);
    }

    [Fact]
    public async Task Resubmitting_the_same_attempt_is_idempotent()
    {
        using var db = NewDb();
        var svc = new AttemptService(db, TimeProvider.System);
        var id = Guid.NewGuid();

        var first = await svc.SubmitAsync(Alice, Dto(id));
        var second = await svc.SubmitAsync(Alice, Dto(id));
        var third = await svc.SubmitAsync(Alice, Dto(id));

        Assert.Equal(SubmitStatus.Created, first.Status);
        Assert.Equal(SubmitStatus.AlreadyExists, second.Status);
        Assert.Equal(SubmitStatus.AlreadyExists, third.Status);
        Assert.Equal(1, await db.Attempts.CountAsync());
    }

    [Fact]
    public async Task Attempt_id_of_another_user_is_a_conflict()
    {
        using var db = NewDb();
        var svc = new AttemptService(db, TimeProvider.System);
        var id = Guid.NewGuid();
        await svc.SubmitAsync(Alice, Dto(id));
        var r = await svc.SubmitAsync(Bob, Dto(id));
        Assert.Equal(SubmitStatus.Conflict, r.Status);
        Assert.Null(await svc.DetailAsync(id, Bob));
    }

    [Fact]
    public async Task Attempt_for_unpublished_or_deleted_test_is_still_accepted()
    {
        using var db = NewDb();
        var test = await db.Tests.SingleAsync();
        test.IsPublished = false;
        test.IsDeleted = true;
        await db.SaveChangesAsync();

        var r = await new AttemptService(db, TimeProvider.System).SubmitAsync(Alice, Dto(Guid.NewGuid()));
        Assert.Equal(SubmitStatus.Created, r.Status);
    }

    [Fact]
    public async Task Invalid_submissions_are_rejected()
    {
        using var db = NewDb();
        var svc = new AttemptService(db, TimeProvider.System);
        Assert.Equal(SubmitStatus.Invalid, (await svc.SubmitAsync(Alice, Dto(Guid.Empty))).Status);
        Assert.Equal(SubmitStatus.TestNotFound, (await svc.SubmitAsync(Alice, Dto(Guid.NewGuid(), testId: 999))).Status);
        Assert.Equal(SubmitStatus.Invalid, (await svc.SubmitAsync(Alice, Dto(Guid.NewGuid()) with { Answers = [] })).Status);
    }
}
