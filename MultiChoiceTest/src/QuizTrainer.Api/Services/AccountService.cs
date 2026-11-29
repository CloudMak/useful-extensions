using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Services;

public class SettingsService(AppDbContext db)
{
    public const string RegistrationEnabledKey = "registrationEnabled";

    public async Task<bool> RegistrationEnabledAsync()
    {
        var s = await db.Settings.FindAsync(RegistrationEnabledKey);
        return s is null || s.Value != "false";
    }

    public async Task SetRegistrationEnabledAsync(bool enabled)
    {
        var s = await db.Settings.FindAsync(RegistrationEnabledKey);
        if (s is null) db.Settings.Add(new AppSetting { Key = RegistrationEnabledKey, Value = enabled ? "true" : "false" });
        else s.Value = enabled ? "true" : "false";
        await db.SaveChangesAsync();
    }
}

/// <summary>Registration rules and initial role assignment.</summary>
public class AccountService(
    AppDbContext db,
    UserManager<ApplicationUser> users,
    RoleManager<ApplicationRole> roles,
    SettingsService settings,
    IOptions<InitialAdminOptions> initialAdmin,
    ILogger<AccountService> log)
{
    private string? InitialAdminEmail => string.IsNullOrWhiteSpace(initialAdmin.Value.Email) ? null : initialAdmin.Value.Email.Trim();

    public bool IsInitialAdmin(string? email) =>
        InitialAdminEmail is not null && string.Equals(email?.Trim(), InitialAdminEmail, StringComparison.OrdinalIgnoreCase);

    public async Task<bool> CanRegisterAsync(string? email) =>
        IsInitialAdmin(email) || !await db.Users.AnyAsync() || await settings.RegistrationEnabledAsync();

    /// <summary>Every user is a Student; the configured initial admin (or the very first user when none is configured) is also Admin.</summary>
    public async Task AssignInitialRolesAsync(ApplicationUser user)
    {
        await users.AddToRoleAsync(user, Roles.Student);
        var makeAdmin = IsInitialAdmin(user.Email)
                        || (InitialAdminEmail is null && (await users.GetUsersInRoleAsync(Roles.Admin)).Count == 0);
        if (makeAdmin) await users.AddToRoleAsync(user, Roles.Admin);
    }

    public async Task<IdentityResult> CreateWithPasswordAsync(ApplicationUser user, string password)
    {
        var result = await users.CreateAsync(user, password);
        if (result.Succeeded) await AssignInitialRolesAsync(user);
        return result;
    }

    public async Task SeedAsync()
    {
        foreach (var name in Roles.All)
        {
            if (!await roles.RoleExistsAsync(name))
                await roles.CreateAsync(new ApplicationRole(name));
        }

        var email = InitialAdminEmail;
        if (email is null) return;

        var user = await users.FindByEmailAsync(email);
        if (user is null)
        {
            var password = initialAdmin.Value.Password;
            if (string.IsNullOrEmpty(password)) return; // will become admin on registration / Google sign-in
            user = new ApplicationUser { UserName = email, Email = email, EmailConfirmed = true };
            var result = await CreateWithPasswordAsync(user, password);
            if (!result.Succeeded)
                log.LogError("Could not create the initial admin: {Errors}", string.Join("; ", result.Errors.Select(e => e.Description)));
            else
                log.LogInformation("Initial admin {Email} created", email);
            return;
        }

        foreach (var role in Roles.All)
        {
            if (!await users.IsInRoleAsync(user, role)) await users.AddToRoleAsync(user, role);
        }
    }
}
