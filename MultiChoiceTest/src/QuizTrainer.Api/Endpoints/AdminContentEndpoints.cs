using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Import;

namespace QuizTrainer.Api.Endpoints;

public static class AdminContentEndpoints
{
    public record TestListItemDto(int Id, int GroupId, string Key, string Title, bool IsPublished, int Order, int QuestionCount, DateTimeOffset UpdatedAt);
    public record GroupWithTestsDto(int Id, string Title, int Order, List<TestListItemDto> Tests);
    public record GroupEdit(string Title);
    public record ReorderRequest(List<int> Ids);
    public record TestCreate(string Key, string Title, string? Description);
    public record TestEdit(int GroupId, string Key, string Title, string? Description, bool ShuffleQuestions, bool ShuffleOptions, bool IsPublished);
    public record AdminOptionDto(int Number, string Text, bool IsCorrect);
    public record AdminQuestionDto(int Id, string Key, string Type, string Text, string? Explanation, int Order, List<AdminOptionDto> Options);
    public record AdminTestDto(int Id, int GroupId, string Key, string Title, string Description, bool ShuffleQuestions, bool ShuffleOptions,
        bool IsPublished, DateTimeOffset UpdatedAt, List<AdminQuestionDto> Questions);
    public record QuestionEdit(string Key, string? Type, string Text, string? Explanation, List<AdminOptionDto> Options);
    public record ImportRequest(int GroupId, string Json);
    public record ImportPlanDto(bool IsNew, int? TestId, string Key, string Title, bool TestChanged,
        List<string> Created, List<string> Updated, List<string> Unchanged, List<string> Removed);
    public record ImportPreviewDto(bool Valid, List<string> Errors, List<string> Warnings, ImportPlanDto? Plan);

    public static void MapAdminContent(this IEndpointRouteBuilder app)
    {
        var g = app.MapGroup("/api/admin").RequireAuthorization(p => p.RequireRole(Roles.Admin));

        // ---------- groups ----------
        g.MapGet("/groups", async (AppDbContext db) =>
        {
            var groups = await db.Groups.AsNoTracking().Where(x => !x.IsDeleted).OrderBy(x => x.Order).ThenBy(x => x.Id).ToListAsync();
            var tests = await db.Tests.AsNoTracking().Where(t => !t.IsDeleted)
                .OrderBy(t => t.Order).ThenBy(t => t.Id)
                .Select(t => new TestListItemDto(t.Id, t.GroupId, t.Key, t.Title, t.IsPublished, t.Order,
                    t.Questions.Count(q => !q.IsDeleted), t.UpdatedAt))
                .ToListAsync();
            return groups.Select(gr => new GroupWithTestsDto(gr.Id, gr.Title, gr.Order, tests.Where(t => t.GroupId == gr.Id).ToList())).ToList();
        });

        g.MapPost("/groups", async (GroupEdit req, AppDbContext db) =>
        {
            if (string.IsNullOrWhiteSpace(req.Title)) return Api.BadRequest("validation", "Title is required");
            var max = await db.Groups.Where(x => !x.IsDeleted).MaxAsync(x => (int?)x.Order) ?? -1;
            var group = new Group { Title = req.Title.Trim(), Order = max + 1 };
            db.Groups.Add(group);
            await db.SaveChangesAsync();
            return Results.Ok(new { group.Id });
        });

        g.MapPut("/groups/{id:int}", async (int id, GroupEdit req, AppDbContext db) =>
        {
            var group = await db.Groups.FirstOrDefaultAsync(x => x.Id == id && !x.IsDeleted);
            if (group is null) return Api.NotFound();
            if (string.IsNullOrWhiteSpace(req.Title)) return Api.BadRequest("validation", "Title is required");
            group.Title = req.Title.Trim();
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapDelete("/groups/{id:int}", async (int id, AppDbContext db) =>
        {
            var group = await db.Groups.FirstOrDefaultAsync(x => x.Id == id && !x.IsDeleted);
            if (group is null) return Api.NotFound();
            if (await db.Tests.AnyAsync(t => t.GroupId == id && !t.IsDeleted))
                return Api.Conflict("group_not_empty", "Delete or move the tests of this group first");
            group.IsDeleted = true;
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapPost("/groups/reorder", async (ReorderRequest req, AppDbContext db) =>
        {
            var groups = await db.Groups.Where(x => req.Ids.Contains(x.Id)).ToListAsync();
            ApplyOrder(groups, req.Ids, x => x.Id, (x, o) => x.Order = o);
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        // ---------- tests ----------
        g.MapPost("/groups/{groupId:int}/tests", async (int groupId, TestCreate req, AppDbContext db) =>
        {
            if (!await db.Groups.AnyAsync(x => x.Id == groupId && !x.IsDeleted)) return Api.NotFound("Group not found");
            var key = req.Key?.Trim() ?? "";
            if (!QuizFileParser.IsValidTestKey(key)) return Api.BadRequest("invalid_key", "Key must contain only a-z, 0-9 and '-'");
            if (string.IsNullOrWhiteSpace(req.Title)) return Api.BadRequest("validation", "Title is required");
            if (await db.Tests.AnyAsync(t => t.GroupId == groupId && t.Key == key && !t.IsDeleted))
                return Api.Conflict("key_taken", "A test with this key already exists in the group");
            var max = await db.Tests.Where(t => t.GroupId == groupId && !t.IsDeleted).MaxAsync(t => (int?)t.Order) ?? -1;
            var test = new Test
            {
                GroupId = groupId, Key = key, Title = req.Title.Trim(), Description = req.Description ?? "",
                ShuffleQuestions = true, ShuffleOptions = true, Order = max + 1, IsPublished = false,
            };
            db.Tests.Add(test);
            await db.SaveChangesAsync();
            return Results.Ok(new { test.Id });
        });

        g.MapGet("/tests/{id:int}", async (int id, AppDbContext db) =>
            await LoadTest(db, id, tracking: false) is { } t ? Results.Ok(ToAdminDto(t)) : Api.NotFound());

        g.MapPut("/tests/{id:int}", async (int id, TestEdit req, AppDbContext db, TimeProvider clock) =>
        {
            var test = await db.Tests.FirstOrDefaultAsync(t => t.Id == id && !t.IsDeleted);
            if (test is null) return Api.NotFound();
            var key = req.Key?.Trim() ?? "";
            if (!QuizFileParser.IsValidTestKey(key)) return Api.BadRequest("invalid_key", "Key must contain only a-z, 0-9 and '-'");
            if (string.IsNullOrWhiteSpace(req.Title)) return Api.BadRequest("validation", "Title is required");
            if (!await db.Groups.AnyAsync(x => x.Id == req.GroupId && !x.IsDeleted)) return Api.BadRequest("validation", "Group not found");
            if (await db.Tests.AnyAsync(t => t.Id != id && t.GroupId == req.GroupId && t.Key == key && !t.IsDeleted))
                return Api.Conflict("key_taken", "A test with this key already exists in the group");

            if (test.GroupId != req.GroupId)
                test.Order = (await db.Tests.Where(t => t.GroupId == req.GroupId && !t.IsDeleted).MaxAsync(t => (int?)t.Order) ?? -1) + 1;
            test.GroupId = req.GroupId;
            test.Key = key;
            test.Title = req.Title.Trim();
            test.Description = req.Description ?? "";
            test.ShuffleQuestions = req.ShuffleQuestions;
            test.ShuffleOptions = req.ShuffleOptions;
            test.IsPublished = req.IsPublished;
            test.UpdatedAt = clock.GetUtcNow();
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapDelete("/tests/{id:int}", async (int id, AppDbContext db) =>
        {
            var test = await db.Tests.FirstOrDefaultAsync(t => t.Id == id && !t.IsDeleted);
            if (test is null) return Api.NotFound();
            test.IsDeleted = true; // attempt history keeps pointing at it
            test.IsPublished = false;
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapPost("/groups/{groupId:int}/tests/reorder", async (int groupId, ReorderRequest req, AppDbContext db) =>
        {
            var tests = await db.Tests.Where(t => t.GroupId == groupId && req.Ids.Contains(t.Id)).ToListAsync();
            ApplyOrder(tests, req.Ids, t => t.Id, (t, o) => t.Order = o);
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        // ---------- questions ----------
        g.MapPost("/tests/{testId:int}/questions", async (int testId, QuestionEdit req, AppDbContext db, TimeProvider clock) =>
        {
            var test = await LoadTest(db, testId, tracking: true);
            if (test is null) return Api.NotFound();
            var (fq, errors) = ToFileQuestion(req);
            if (errors.Count > 0) return Api.BadRequest("validation", "The question is invalid", errors);
            if (test.Questions.Any(q => !q.IsDeleted && q.Key == fq.Key))
                return Api.Conflict("key_taken", "A question with this key already exists in the test");

            var question = new Question { Key = fq.Key, Order = (test.Questions.Where(q => !q.IsDeleted).Max(q => (int?)q.Order) ?? -1) + 1 };
            TestImporter.ApplyQuestion(question, fq);
            test.Questions.Add(question);
            test.UpdatedAt = clock.GetUtcNow();
            await db.SaveChangesAsync();
            return Results.Ok(new { question.Id });
        });

        g.MapPut("/questions/{id:int}", async (int id, QuestionEdit req, AppDbContext db, TimeProvider clock) =>
        {
            var question = await db.Questions.Include(q => q.Options).Include(q => q.Test)
                .FirstOrDefaultAsync(q => q.Id == id && !q.IsDeleted);
            if (question is null) return Api.NotFound();
            var (fq, errors) = ToFileQuestion(req);
            if (errors.Count > 0) return Api.BadRequest("validation", "The question is invalid", errors);
            if (await db.Questions.AnyAsync(q => q.TestId == question.TestId && q.Id != id && !q.IsDeleted && q.Key == fq.Key))
                return Api.Conflict("key_taken", "A question with this key already exists in the test");

            question.Key = fq.Key;
            TestImporter.ApplyQuestion(question, fq);
            question.Test.UpdatedAt = clock.GetUtcNow();
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapDelete("/questions/{id:int}", async (int id, AppDbContext db, TimeProvider clock) =>
        {
            var question = await db.Questions.Include(q => q.Test).FirstOrDefaultAsync(q => q.Id == id && !q.IsDeleted);
            if (question is null) return Api.NotFound();
            question.IsDeleted = true;
            question.Test.UpdatedAt = clock.GetUtcNow();
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        g.MapPost("/tests/{testId:int}/questions/reorder", async (int testId, ReorderRequest req, AppDbContext db, TimeProvider clock) =>
        {
            var test = await db.Tests.FirstOrDefaultAsync(t => t.Id == testId && !t.IsDeleted);
            if (test is null) return Api.NotFound();
            var questions = await db.Questions.Where(q => q.TestId == testId && !q.IsDeleted && req.Ids.Contains(q.Id)).ToListAsync();
            ApplyOrder(questions, req.Ids, q => q.Id, (q, o) => q.Order = o);
            test.UpdatedAt = clock.GetUtcNow();
            await db.SaveChangesAsync();
            return Results.NoContent();
        });

        // ---------- import / export ----------
        g.MapPost("/import/preview", async (ImportRequest req, AppDbContext db) =>
        {
            var (preview, _, _) = await PrepareImport(db, req);
            return Results.Ok(preview);
        });

        g.MapPost("/import/apply", async (ImportRequest req, AppDbContext db, TimeProvider clock) =>
        {
            var (preview, file, existing) = await PrepareImport(db, req);
            if (!preview.Valid || file is null) return Results.Json(preview, statusCode: 400);

            var isNew = existing is null;
            var test = existing ?? new Test
            {
                GroupId = req.GroupId,
                Order = (await db.Tests.Where(t => t.GroupId == req.GroupId && !t.IsDeleted).MaxAsync(t => (int?)t.Order) ?? -1) + 1,
                IsPublished = false,
            };
            var plan = TestImporter.Apply(test, file, isNew, clock.GetUtcNow());
            if (isNew) db.Tests.Add(test);
            await db.SaveChangesAsync();
            return Results.Ok(preview with { Plan = ToPlanDto(plan, test.Id, file) });
        });

        g.MapGet("/tests/{id:int}/export", async (int id, AppDbContext db) =>
        {
            var test = await LoadTest(db, id, tracking: false);
            if (test is null) return Api.NotFound();
            return Results.File(System.Text.Encoding.UTF8.GetBytes(TestExporter.ToJson(test)), "application/json", TestExporter.FileName(test));
        });

        g.MapGet("/groups/{id:int}/export", async (int id, AppDbContext db) =>
        {
            var group = await db.Groups.AsNoTracking().FirstOrDefaultAsync(x => x.Id == id && !x.IsDeleted);
            if (group is null) return Api.NotFound();
            var tests = await LoadTests(db, db.Tests.Where(t => t.GroupId == id && !t.IsDeleted));
            return Results.File(TestExporter.ToZip(tests), "application/zip", $"{TestExporter.SafeName(group.Title)}.zip");
        });

        g.MapGet("/export", async (AppDbContext db, TimeProvider clock) =>
        {
            var groups = await db.Groups.AsNoTracking().Where(x => !x.IsDeleted).ToDictionaryAsync(x => x.Id);
            var tests = await LoadTests(db, db.Tests.Where(t => !t.IsDeleted && groups.Keys.Contains(t.GroupId)));
            var ordered = tests.OrderBy(t => groups[t.GroupId].Order).ThenBy(t => t.GroupId).ThenBy(t => t.Order);
            var zip = TestExporter.ToZip(ordered, t => groups[t.GroupId].Title);
            return Results.File(zip, "application/zip", $"quiztrainer-export-{clock.GetUtcNow():yyyy-MM-dd}.zip");
        });
    }

    private static async Task<(ImportPreviewDto Preview, QuizFile? File, Test? Existing)> PrepareImport(AppDbContext db, ImportRequest req)
    {
        if (!await db.Groups.AnyAsync(x => x.Id == req.GroupId && !x.IsDeleted))
            return (new ImportPreviewDto(false, ["group: not found"], [], null), null, null);

        var parsed = QuizFileParser.Parse(req.Json ?? "");
        var warnings = parsed.Warnings.Select(w => w.ToString()).ToList();
        if (!parsed.IsValid)
            return (new ImportPreviewDto(false, parsed.Errors.Select(e => e.ToString()).ToList(), warnings, null), null, null);

        var file = parsed.File!;
        var existingId = await db.Tests.Where(t => t.GroupId == req.GroupId && t.Key == file.Key && !t.IsDeleted)
            .Select(t => (int?)t.Id).FirstOrDefaultAsync();
        var existing = existingId is null ? null : await LoadTest(db, existingId.Value, tracking: true);
        var plan = TestImporter.Plan(existing, file);
        return (new ImportPreviewDto(true, [], warnings, ToPlanDto(plan, existing?.Id, file)), file, existing);
    }

    private static ImportPlanDto ToPlanDto(ImportPlan plan, int? testId, QuizFile file) =>
        new(plan.IsNew, testId, file.Key, file.Title, plan.TestChanged, plan.Created, plan.Updated, plan.Unchanged, plan.Removed);

    private static Task<Test?> LoadTest(AppDbContext db, int id, bool tracking)
    {
        var q = db.Tests.Where(t => t.Id == id && !t.IsDeleted)
            .Include(t => t.Questions.Where(x => !x.IsDeleted)).ThenInclude(x => x.Options)
            .AsSplitQuery();
        if (!tracking) q = q.AsNoTracking();
        return q.FirstOrDefaultAsync();
    }

    private static Task<List<Test>> LoadTests(AppDbContext db, IQueryable<Test> query) =>
        query.AsNoTracking()
            .Include(t => t.Questions.Where(x => !x.IsDeleted)).ThenInclude(x => x.Options)
            .AsSplitQuery()
            .OrderBy(t => t.Order).ThenBy(t => t.Id)
            .ToListAsync();

    private static AdminTestDto ToAdminDto(Test t) => new(
        t.Id, t.GroupId, t.Key, t.Title, t.Description, t.ShuffleQuestions, t.ShuffleOptions, t.IsPublished, t.UpdatedAt,
        TestImporter.LiveOrdered(t).Select(q => new AdminQuestionDto(q.Id, q.Key, TestImporter.TypeName(q.Type), q.Text, q.Explanation, q.Order,
            q.Options.OrderBy(o => o.Number).Select(o => new AdminOptionDto(o.Number, o.Text, o.IsCorrect)).ToList())).ToList());

    private static (QuizFileQuestion Question, List<string> Errors) ToFileQuestion(QuestionEdit req)
    {
        var fq = new QuizFileQuestion
        {
            Key = req.Key?.Trim() ?? "",
            Type = string.IsNullOrEmpty(req.Type) ? "single" : req.Type,
            Text = req.Text ?? "",
            Explanation = string.IsNullOrWhiteSpace(req.Explanation) ? null : req.Explanation,
            Options = (req.Options ?? []).Select(o => new QuizFileOption { Number = o.Number, Text = o.Text ?? "" }).ToList(),
            Correct = (req.Options ?? []).Where(o => o.IsCorrect).Select(o => o.Number).ToList(),
        };
        var errors = QuizFileParser.ValidateQuestion(fq, "question").Select(e => e.ToString()).ToList();
        return (fq, errors);
    }

    private static void ApplyOrder<T>(List<T> items, List<int> ids, Func<T, int> id, Action<T, int> set)
    {
        var index = ids.Select((x, i) => (x, i)).GroupBy(p => p.x).ToDictionary(g => g.Key, g => g.First().i);
        foreach (var item in items)
            if (index.TryGetValue(id(item), out var i)) set(item, i);
    }
}
