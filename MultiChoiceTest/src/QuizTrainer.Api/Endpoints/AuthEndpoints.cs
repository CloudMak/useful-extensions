using System.Security.Claims;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using QuizTrainer.Api.Auth;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Services;

namespace QuizTrainer.Api.Endpoints;

public static class AuthEndpoints
{
    public const string ExternalScheme = "External";
    public const string GoogleScheme = "Google";

    public record UserDto(Guid Id, string Email, string? DisplayName, IReadOnlyList<string> Roles, string? Language, bool HasPassword);
    public record AuthConfigDto(bool GoogleEnabled, bool RegistrationEnabled);
    public record LoginRequest(string Email, string Password);
    public record RegisterRequest(string Email, string Password, string? DisplayName);
    public record ProfileRequest(string? DisplayName, string? Language);
    public record ChangePasswordRequest(string? CurrentPassword, string NewPassword);

    public static void MapAuth(this IEndpointRouteBuilder app)
    {
        var g = app.MapGroup("/api/auth");

        g.MapGet("/config", async (SettingsService settings, IOptions<GoogleOptions> google, AppDbContext db) =>
            new AuthConfigDto(google.Value.Enabled, await settings.RegistrationEnabledAsync() || !await db.Users.AnyAsync()));

        g.MapGet("/me", async (ClaimsPrincipal principal, UserManager<ApplicationUser> users) =>
        {
            var user = await users.FindByIdAsync(principal.UserId().ToString());
            return user is null ? Results.Unauthorized() : Results.Ok(await ToDto(user, users));
        }).RequireAuthorization();

        g.MapPut("/me", async (ProfileRequest req, ClaimsPrincipal principal, UserManager<ApplicationUser> users) =>
        {
            var user = await users.FindByIdAsync(principal.UserId().ToString());
            if (user is null) return Results.Unauthorized();
            if (req.Language is not null)
            {
                if (req.Language is not ("en" or "ru" or "")) return Api.BadRequest("validation", "Unsupported language");
                user.Language = req.Language == "" ? null : req.Language;
            }
            if (req.DisplayName is not null) user.DisplayName = string.IsNullOrWhiteSpace(req.DisplayName) ? null : req.DisplayName.Trim();
            await users.UpdateAsync(user);
            return Results.Ok(await ToDto(user, users));
        }).RequireAuthorization();

        g.MapPost("/login", async (LoginRequest req, HttpContext http, UserManager<ApplicationUser> users,
            SignInManager<ApplicationUser> signIn, SessionService sessions) =>
        {
            var user = await users.FindByEmailAsync(req.Email?.Trim() ?? "");
            if (user is null || !await users.HasPasswordAsync(user))
                return Api.Error(401, "invalid_credentials", "Wrong email or password");
            if (user.IsBlocked)
                return Api.Error(403, "blocked", "The account is blocked");

            var check = await signIn.CheckPasswordSignInAsync(user, req.Password ?? "", lockoutOnFailure: true);
            if (check.IsLockedOut) return Api.Error(429, "locked_out", "Too many failed attempts, try again later");
            if (!check.Succeeded) return Api.Error(401, "invalid_credentials", "Wrong email or password");

            await sessions.CreateAsync(http, user);
            return Results.Ok(await ToDto(user, users));
        });

        g.MapPost("/register", async (RegisterRequest req, HttpContext http, UserManager<ApplicationUser> users,
            AccountService accounts, SessionService sessions) =>
        {
            var email = req.Email?.Trim() ?? "";
            if (!email.Contains('@') || email.Length > 256)
                return Api.BadRequest("validation", "Enter a valid email");
            if (!await accounts.CanRegisterAsync(email))
                return Api.Error(403, "registration_disabled", "Registration is disabled");
            if (await users.FindByEmailAsync(email) is not null)
                return Api.Conflict("email_taken", "An account with this email already exists");

            var user = new ApplicationUser
            {
                UserName = email,
                Email = email,
                DisplayName = string.IsNullOrWhiteSpace(req.DisplayName) ? null : req.DisplayName.Trim(),
            };
            var result = await accounts.CreateWithPasswordAsync(user, req.Password ?? "");
            if (!result.Succeeded)
                return Api.BadRequest("password_invalid", "The password does not meet the requirements",
                    result.Errors.Select(e => e.Description).ToList());

            await sessions.CreateAsync(http, user);
            return Results.Ok(await ToDto(user, users));
        });

        g.MapPost("/logout", async (HttpContext http, SessionService sessions) =>
        {
            await sessions.RevokeCurrentAsync(http);
            return Results.NoContent();
        });

        g.MapPost("/change-password", async (ChangePasswordRequest req, ClaimsPrincipal principal, UserManager<ApplicationUser> users) =>
        {
            var user = await users.FindByIdAsync(principal.UserId().ToString());
            if (user is null) return Results.Unauthorized();
            var result = await users.HasPasswordAsync(user)
                ? await users.ChangePasswordAsync(user, req.CurrentPassword ?? "", req.NewPassword ?? "")
                : await users.AddPasswordAsync(user, req.NewPassword ?? "");
            return result.Succeeded
                ? Results.NoContent()
                : Api.BadRequest("password_invalid", "Could not change the password", result.Errors.Select(e => e.Description).ToList());
        }).RequireAuthorization();

        // Google sign-in: /api/auth/google → Google → /signin-google (handler) → /api/auth/google/complete.
        g.MapGet("/google", (string? returnUrl, IOptions<GoogleOptions> google) =>
        {
            if (!google.Value.Enabled) return Results.Redirect("/login?error=google_disabled");
            var props = new AuthenticationProperties
            {
                RedirectUri = "/api/auth/google/complete?returnUrl=" + Uri.EscapeDataString(SafeReturnUrl(returnUrl)),
            };
            return Results.Challenge(props, [GoogleScheme]);
        });

        g.MapGet("/google/complete", async (string? returnUrl, HttpContext http, UserManager<ApplicationUser> users,
            AccountService accounts, SessionService sessions, ILoggerFactory lf) =>
        {
            var log = lf.CreateLogger("GoogleSignIn");
            var ext = await http.AuthenticateAsync(ExternalScheme);
            await http.SignOutAsync(ExternalScheme);
            if (!ext.Succeeded || ext.Principal is null) return Results.Redirect("/login?error=google_failed");

            var subject = ext.Principal.FindFirstValue(ClaimTypes.NameIdentifier);
            var email = ext.Principal.FindFirstValue(ClaimTypes.Email);
            var verified = ext.Principal.FindFirstValue("email_verified");
            var name = ext.Principal.FindFirstValue(ClaimTypes.Name);
            if (string.IsNullOrEmpty(subject) || string.IsNullOrEmpty(email))
                return Results.Redirect("/login?error=google_failed");

            var user = await users.FindByLoginAsync(GoogleScheme, subject);
            if (user is null)
            {
                user = await users.FindByEmailAsync(email);
                if (user is not null)
                {
                    // Link only verified Google emails to an existing account.
                    if (string.Equals(verified, "false", StringComparison.OrdinalIgnoreCase))
                        return Results.Redirect("/login?error=google_unverified");
                }
                else
                {
                    if (!await accounts.CanRegisterAsync(email)) return Results.Redirect("/login?error=registration_disabled");
                    user = new ApplicationUser { UserName = email, Email = email, EmailConfirmed = true, DisplayName = name };
                    var created = await users.CreateAsync(user);
                    if (!created.Succeeded)
                    {
                        log.LogWarning("Google user creation failed: {Errors}", string.Join("; ", created.Errors.Select(e => e.Description)));
                        return Results.Redirect("/login?error=google_failed");
                    }
                    await accounts.AssignInitialRolesAsync(user);
                }
                await users.AddLoginAsync(user, new UserLoginInfo(GoogleScheme, subject, "Google"));
            }

            if (user.IsBlocked) return Results.Redirect("/login?error=blocked");
            await sessions.CreateAsync(http, user);
            return Results.Redirect(SafeReturnUrl(returnUrl));
        });
    }

    private static string SafeReturnUrl(string? url) =>
        !string.IsNullOrEmpty(url) && url.StartsWith('/') && !url.StartsWith("//") && !url.StartsWith("/\\") ? url : "/";

    public static async Task<UserDto> ToDto(ApplicationUser user, UserManager<ApplicationUser> users) =>
        new(user.Id, user.Email ?? "", user.DisplayName, (await users.GetRolesAsync(user)).Order().ToList(), user.Language,
            await users.HasPasswordAsync(user));
}
