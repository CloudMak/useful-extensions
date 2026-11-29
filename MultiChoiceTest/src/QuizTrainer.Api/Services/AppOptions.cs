namespace QuizTrainer.Api.Services;

/// <summary>Bound from configuration / environment variables (e.g. <c>App__PublicUrl</c>, <c>InitialAdmin__Email</c>).</summary>
public class AppOptions
{
    /// <summary>Public base URL such as https://quiz.example.com. When set, it overrides scheme/host of incoming requests.</summary>
    public string? PublicUrl { get; set; }
}

public class InitialAdminOptions
{
    public string? Email { get; set; }
    /// <summary>Optional: when set, the admin account is created on startup if it does not exist.</summary>
    public string? Password { get; set; }
}

public class GoogleOptions
{
    public string? ClientId { get; set; }
    public string? ClientSecret { get; set; }
    public bool Enabled => !string.IsNullOrWhiteSpace(ClientId) && !string.IsNullOrWhiteSpace(ClientSecret);
}
