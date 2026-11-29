using Microsoft.AspNetCore.Identity;

namespace QuizTrainer.Api.Domain;

public static class Roles
{
    public const string Admin = "Admin";
    public const string Student = "Student";
    public static readonly string[] All = [Admin, Student];
}

public class ApplicationUser : IdentityUser<Guid>
{
    public string? DisplayName { get; set; }
    /// <summary>UI language chosen by the user ("en" / "ru"), null = follow the browser.</summary>
    public string? Language { get; set; }
    public bool IsBlocked { get; set; }
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
    public DateTimeOffset? LastSeenAt { get; set; }
}

public class ApplicationRole : IdentityRole<Guid>
{
    public ApplicationRole() { }
    public ApplicationRole(string name) : base(name) { }
}

/// <summary>Long-lived, revocable login session. The cookie holds a random token; only its hash is stored.</summary>
public class UserSession
{
    public Guid Id { get; set; } = Guid.NewGuid();
    public Guid UserId { get; set; }
    public ApplicationUser User { get; set; } = null!;
    public string TokenHash { get; set; } = "";
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
    public DateTimeOffset LastSeenAt { get; set; } = DateTimeOffset.UtcNow;
    public DateTimeOffset ExpiresAt { get; set; }
    public DateTimeOffset? RevokedAt { get; set; }
    public string? UserAgent { get; set; }
}

public class Group
{
    public int Id { get; set; }
    public string Title { get; set; } = "";
    public int Order { get; set; }
    /// <summary>Soft delete: deleted groups may still be referenced by deleted tests with attempt history.</summary>
    public bool IsDeleted { get; set; }
    public List<Test> Tests { get; set; } = [];
}

public class Test
{
    public int Id { get; set; }
    public int GroupId { get; set; }
    public Group Group { get; set; } = null!;
    public string Key { get; set; } = "";
    public string Title { get; set; } = "";
    public string Description { get; set; } = "";
    public bool ShuffleQuestions { get; set; }
    public bool ShuffleOptions { get; set; }
    public int Order { get; set; }
    public bool IsPublished { get; set; }
    public bool IsDeleted { get; set; }
    public DateTimeOffset UpdatedAt { get; set; } = DateTimeOffset.UtcNow;
    public List<Question> Questions { get; set; } = [];
}

public enum QuestionType
{
    Single = 0,
    Multiple = 1,
}

public class Question
{
    public int Id { get; set; }
    public int TestId { get; set; }
    public Test Test { get; set; } = null!;
    public string Key { get; set; } = "";
    public QuestionType Type { get; set; }
    public string Text { get; set; } = "";
    public string? Explanation { get; set; }
    public int Order { get; set; }
    public bool IsDeleted { get; set; }
    public List<Option> Options { get; set; } = [];
}

public class Option
{
    public int Id { get; set; }
    public int QuestionId { get; set; }
    public int Number { get; set; }
    public string Text { get; set; } = "";
    public bool IsCorrect { get; set; }
}

public enum FeedbackMode
{
    Immediate = 0,
    AtTheEnd = 1,
}

public class Attempt
{
    /// <summary>Generated on the client so that offline submissions are idempotent.</summary>
    public Guid Id { get; set; }
    public Guid UserId { get; set; }
    public ApplicationUser User { get; set; } = null!;
    public int TestId { get; set; }
    public Test Test { get; set; } = null!;
    public string TestTitle { get; set; } = "";
    public bool ShuffleQuestions { get; set; }
    public bool ShuffleOptions { get; set; }
    public FeedbackMode FeedbackMode { get; set; }
    public DateTimeOffset StartedAt { get; set; }
    public DateTimeOffset FinishedAt { get; set; }
    public DateTimeOffset ReceivedAt { get; set; } = DateTimeOffset.UtcNow;
    public int Correct { get; set; }
    public int Total { get; set; }
    public int ScorePercent { get; set; }
    /// <summary>Per-question answers with a snapshot of the question (jsonb), see <see cref="AttemptAnswer"/>.</summary>
    public string AnswersJson { get; set; } = "[]";
}

/// <summary>Snapshot of one answered question stored inside an attempt.</summary>
public class AttemptAnswer
{
    public int QuestionId { get; set; }
    public string QuestionKey { get; set; } = "";
    public string Type { get; set; } = "single";
    public string Text { get; set; } = "";
    public string? Explanation { get; set; }
    /// <summary>Options in the order they were displayed to the student.</summary>
    public List<AttemptOption> Options { get; set; } = [];
    public List<int> Selected { get; set; } = [];
    public List<int> Correct { get; set; } = [];
    public bool ShownAnswer { get; set; }
    public bool IsCorrect { get; set; }
}

public class AttemptOption
{
    public int Number { get; set; }
    public string Text { get; set; } = "";
}

public class AppSetting
{
    public string Key { get; set; } = "";
    public string Value { get; set; } = "";
}
