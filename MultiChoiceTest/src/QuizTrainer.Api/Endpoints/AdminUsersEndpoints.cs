using System.Security.Claims;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Auth;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Services;

namespace QuizTrainer.Api.Endpoints;

public static class AdminUsersEndpoints
{
    public record AdminUserDto(Guid Id, string Email, string? DisplayName, List<string> Roles, bool IsBlocked, bool HasPassword,
        bool HasGoogle, DateTimeOffset CreatedAt, DateTimeOffset? LastSeenAt, int ActiveSessions, int AttemptCount);
    public record RolesRequest(List<string> Roles);
    public record BlockRequest(bool Blocked);
    public record ResetPasswordRequest(string NewPassword);
    public record SettingsDto(bool RegistrationEnabled);

    public static void MapAdminUsers(this IEndpointRouteBuilder app)
    {
        var g = app.MapGroup("/api/admin").RequireAuthorization(p => p.RequireRole(Roles.Admin));

        g.MapGet("/users", async (AppDbContext db, TimeProvider clock) =>
        {
            var now = clock.GetUtcNow();
            var roleNames = await db.Roles.ToDictionaryAsync(r => r.Id, r => r.Name ?? "");
            var userRoles = await db.UserRoles.ToListAsync();
            var google = (await db.UserLogins.Where(l => l.LoginProvider == AuthEndpoints.GoogleScheme).Select(l => l.UserId).ToListAsync()).ToHashSet();
            var sessions = await db.Sessions.Where(s => s.RevokedAt == null && s.ExpiresAt > now)
                .GroupBy(s => s.UserId).Select(x => new { x.Key, Count = x.Count() }).ToDictionaryAsync(x => x.Key, x => x.Count);
            var attempts = await db.Attempts.GroupBy(a => a.UserId).Select(x => new { x.Key, Count = x.Count() })
                .ToDictionaryAsync(x => x.Key, x => x.Count);
            var users = await db.Users.AsNoTracking().OrderBy(u => u.Email).ToListAsync();
            return users.Select(u => new AdminUserDto(
                u.Id, u.Email ?? "", u.DisplayName,
                userRoles.Where(r => r.UserId == u.Id).Select(r => roleNames.GetValueOrDefault(r.RoleId, "")).Order().ToList(),
                u.IsBlocked, u.PasswordHash is not null, google.Contains(u.Id), u.CreatedAt, u.LastSeenAt,
                sessions.GetValueOrDefault(u.Id), attempts.GetValueOrDefault(u.Id))).ToList();
        });

        g.MapPut("/users/{id:guid}/roles", async (Guid id, RolesRequest req, ClaimsPrincipal me, UserManager<ApplicationUser> users) =>
        {
            var user = await users.FindByIdAsync(id.ToString());
            if (user is null) return Api.NotFound();
            var wanted = (req.Roles ?? []).Where(r => Roles.All.Contains(r)).ToHashSet();
            if (id == me.UserId() && !wanted.Contains(Roles.Admin))
                return Api.BadRequest("self_admin", "You cannot remove the Admin role from yourself");
            var current = await users.GetRolesAsync(user);
            await users.RemoveFromRolesAsync(user, current.Where(r => !wanted.Contains(r)));
            await users.AddToRolesAsync(user, wanted.Where(r => !current.Contains(r)));
            return Results.NoContent();
        });

        g.MapPost("/users/{id:guid}/block", async (Guid id, BlockRequest req, ClaimsPrincipal me, UserManager<ApplicationUser> users,
            SessionService sessions) =>
        {
            if (id == me.UserId()) return Api.BadRequest("self_block", "You cannot block yourself");
            var user = await users.FindByIdAsync(id.ToString());
            if (user is null) return Api.NotFound();
            user.IsBlocked = req.Blocked;
            await users.UpdateAsync(user);
            if (req.Blocked) await sessions.RevokeAllAsync(id);
            return Results.NoContent();
        });

        g.MapPost("/users/{id:guid}/revoke-sessions", async (Guid id, UserManager<ApplicationUser> users, SessionService sessions) =>
        {
            if (await users.FindByIdAsync(id.ToString()) is null) return Api.NotFound();
            var count = await sessions.RevokeAllAsync(id);
            return Results.Ok(new { revoked = count });
        });

        g.MapPost("/users/{id:guid}/reset-password", async (Guid id, ResetPasswordRequest req, UserManager<ApplicationUser> users) =>
        {
            var user = await users.FindByIdAsync(id.ToString());
            if (user is null) return Api.NotFound();
            IdentityResult result;
            if (await users.HasPasswordAsync(user))
            {
                var token = await users.GeneratePasswordResetTokenAsync(user);
                result = await users.ResetPasswordAsync(user, token, req.NewPassword ?? "");
            }
            else
            {
                result = await users.AddPasswordAsync(user, req.NewPassword ?? "");
            }
            if (!result.Succeeded)
                return Api.BadRequest("password_invalid", "Could not set the password", result.Errors.Select(e => e.Description).ToList());
            await users.SetLockoutEndDateAsync(user, null);
            await users.ResetAccessFailedCountAsync(user);
            return Results.NoContent();
        });

        // ---------- results ----------
        g.MapGet("/attempts", async (Guid? userId, int? testId, AppDbContext db, AttemptService attempts) =>
        {
            var q = db.Attempts.AsNoTracking();
            if (userId is not null) q = q.Where(a => a.UserId == userId);
            if (testId is not null) q = q.Where(a => a.TestId == testId);
            return await attempts.Summaries(q.OrderByDescending(a => a.FinishedAt).Take(1000)).ToListAsync();
        });

        g.MapGet("/attempts/{id:guid}", async (Guid id, AttemptService attempts) =>
            await attempts.DetailAsync(id, null) is { } d ? Results.Ok(d) : Api.NotFound());

        // ---------- settings ----------
        g.MapGet("/settings", async (SettingsService settings) => new SettingsDto(await settings.RegistrationEnabledAsync()));

        g.MapPut("/settings", async (SettingsDto req, SettingsService settings) =>
        {
            await settings.SetRegistrationEnabledAsync(req.RegistrationEnabled);
            return Results.NoContent();
        });
    }
}
