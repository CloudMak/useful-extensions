using System.Security.Claims;
using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using Microsoft.AspNetCore.Authentication;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Auth;

public static class SessionDefaults
{
    public const string Scheme = "Session";
    public const string CookieName = "qt_session";
    public const string SessionIdClaim = "sid";
    /// <summary>Lifetime of a session since its last use; every use slides it forward.</summary>
    public static readonly TimeSpan Lifetime = TimeSpan.FromDays(365);
    /// <summary>How often the cookie and the database row are refreshed.</summary>
    public static readonly TimeSpan RenewAfter = TimeSpan.FromHours(12);
}

/// <summary>Creates, renews and revokes long-lived sessions (the "refresh token" lives in an HttpOnly cookie).</summary>
public class SessionService(AppDbContext db, TimeProvider clock)
{
    public static string Hash(string token) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(token)));

    public async Task CreateAsync(HttpContext http, ApplicationUser user)
    {
        var token = Convert.ToBase64String(RandomNumberGenerator.GetBytes(32))
            .Replace('+', '-').Replace('/', '_').TrimEnd('=');
        var now = clock.GetUtcNow();
        var ua = http.Request.Headers.UserAgent.ToString();
        db.Sessions.Add(new UserSession
        {
            UserId = user.Id,
            TokenHash = Hash(token),
            CreatedAt = now,
            LastSeenAt = now,
            ExpiresAt = now + SessionDefaults.Lifetime,
            UserAgent = ua.Length > 500 ? ua[..500] : ua,
        });
        user.LastSeenAt = now;
        await db.SaveChangesAsync();
        WriteCookie(http, token, now + SessionDefaults.Lifetime);
    }

    public async Task RevokeCurrentAsync(HttpContext http)
    {
        if (http.Request.Cookies.TryGetValue(SessionDefaults.CookieName, out var token) && !string.IsNullOrEmpty(token))
        {
            var hash = Hash(token);
            var s = await db.Sessions.FirstOrDefaultAsync(x => x.TokenHash == hash);
            if (s is not null && s.RevokedAt is null)
            {
                s.RevokedAt = clock.GetUtcNow();
                await db.SaveChangesAsync();
            }
        }
        http.Response.Cookies.Delete(SessionDefaults.CookieName, CookieOptions(http, null));
    }

    public async Task<int> RevokeAllAsync(Guid userId)
    {
        var now = clock.GetUtcNow();
        var active = await db.Sessions.Where(s => s.UserId == userId && s.RevokedAt == null).ToListAsync();
        foreach (var s in active) s.RevokedAt = now;
        await db.SaveChangesAsync();
        return active.Count;
    }

    public static void WriteCookie(HttpContext http, string token, DateTimeOffset expires) =>
        http.Response.Cookies.Append(SessionDefaults.CookieName, token, CookieOptions(http, expires));

    private static CookieOptions CookieOptions(HttpContext http, DateTimeOffset? expires) => new()
    {
        HttpOnly = true,
        Secure = http.Request.IsHttps,
        SameSite = SameSiteMode.Lax,
        Path = "/",
        Expires = expires,
        IsEssential = true,
    };
}

public class SessionAuthHandler(
    IOptionsMonitor<AuthenticationSchemeOptions> options,
    ILoggerFactory logger,
    UrlEncoder encoder,
    AppDbContext db,
    TimeProvider clock)
    : AuthenticationHandler<AuthenticationSchemeOptions>(options, logger, encoder)
{
    protected override async Task<AuthenticateResult> HandleAuthenticateAsync()
    {
        if (!Request.Cookies.TryGetValue(SessionDefaults.CookieName, out var token) || string.IsNullOrEmpty(token))
            return AuthenticateResult.NoResult();

        var hash = SessionService.Hash(token);
        var session = await db.Sessions.Include(s => s.User).FirstOrDefaultAsync(s => s.TokenHash == hash);
        var now = clock.GetUtcNow();
        if (session is null || session.RevokedAt is not null || session.ExpiresAt <= now)
            return AuthenticateResult.Fail("Session is not valid");
        if (session.User.IsBlocked)
            return AuthenticateResult.Fail("User is blocked");

        // Sliding renewal: the session never expires while the app is used at least once a year.
        if (now - session.LastSeenAt > SessionDefaults.RenewAfter)
        {
            session.LastSeenAt = now;
            session.ExpiresAt = now + SessionDefaults.Lifetime;
            session.User.LastSeenAt = now;
            await db.SaveChangesAsync();
            SessionService.WriteCookie(Context, token, session.ExpiresAt);
        }

        var roles = await (from ur in db.UserRoles
                           join r in db.Roles on ur.RoleId equals r.Id
                           where ur.UserId == session.UserId
                           select r.Name).ToListAsync();

        var claims = new List<Claim>
        {
            new(ClaimTypes.NameIdentifier, session.UserId.ToString()),
            new(ClaimTypes.Email, session.User.Email ?? ""),
            new(SessionDefaults.SessionIdClaim, session.Id.ToString()),
        };
        claims.AddRange(roles.Where(r => r is not null).Select(r => new Claim(ClaimTypes.Role, r!)));
        var identity = new ClaimsIdentity(claims, SessionDefaults.Scheme);
        return AuthenticateResult.Success(new AuthenticationTicket(new ClaimsPrincipal(identity), SessionDefaults.Scheme));
    }

    protected override Task HandleChallengeAsync(AuthenticationProperties properties)
    {
        Response.StatusCode = StatusCodes.Status401Unauthorized;
        return Task.CompletedTask;
    }

    protected override Task HandleForbiddenAsync(AuthenticationProperties properties)
    {
        Response.StatusCode = StatusCodes.Status403Forbidden;
        return Task.CompletedTask;
    }
}

public static class ClaimsExtensions
{
    public static Guid UserId(this ClaimsPrincipal user) =>
        Guid.Parse(user.FindFirstValue(ClaimTypes.NameIdentifier)!);
}
