using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.AspNetCore.HttpOverrides;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Auth;
using QuizTrainer.Api.Data;
using QuizTrainer.Api.Domain;
using QuizTrainer.Api.Endpoints;
using QuizTrainer.Api.Services;

// Docker HEALTHCHECK: the runtime image has no curl, so the app checks itself.
if (args.Contains("--healthcheck"))
{
    var port = Environment.GetEnvironmentVariable("ASPNETCORE_HTTP_PORTS")?.Split(';')[0] ?? "8080";
    try
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(4) };
        var res = await http.GetAsync($"http://127.0.0.1:{port}/api/health");
        return res.IsSuccessStatusCode ? 0 : 1;
    }
    catch
    {
        return 1;
    }
}

var builder = WebApplication.CreateBuilder(args);
var config = builder.Configuration;

builder.Services.Configure<AppOptions>(config.GetSection("App"));
builder.Services.Configure<InitialAdminOptions>(config.GetSection("InitialAdmin"));
builder.Services.Configure<GoogleOptions>(config.GetSection("Google"));
var google = config.GetSection("Google").Get<GoogleOptions>() ?? new GoogleOptions();

builder.Services.AddSingleton(TimeProvider.System);
builder.Services.AddDbContext<AppDbContext>(o =>
    o.UseNpgsql(config.GetConnectionString("Default") ?? throw new InvalidOperationException("ConnectionStrings__Default is not set")));

builder.Services
    .AddIdentityCore<ApplicationUser>(o =>
    {
        o.User.RequireUniqueEmail = true;
        o.Password.RequiredLength = 8;
        o.Password.RequireDigit = false;
        o.Password.RequireLowercase = false;
        o.Password.RequireUppercase = false;
        o.Password.RequireNonAlphanumeric = false;
        o.Lockout.MaxFailedAccessAttempts = 10;
        o.Lockout.DefaultLockoutTimeSpan = TimeSpan.FromMinutes(5);
    })
    .AddRoles<ApplicationRole>()
    .AddEntityFrameworkStores<AppDbContext>()
    .AddSignInManager()
    .AddDefaultTokenProviders();

var auth = builder.Services
    .AddAuthentication(o =>
    {
        o.DefaultScheme = SessionDefaults.Scheme;
        o.DefaultChallengeScheme = SessionDefaults.Scheme;
    })
    .AddScheme<AuthenticationSchemeOptions, SessionAuthHandler>(SessionDefaults.Scheme, null)
    .AddCookie(AuthEndpoints.ExternalScheme, o =>
    {
        o.Cookie.Name = "qt_external";
        o.ExpireTimeSpan = TimeSpan.FromMinutes(10);
    });
if (google.Enabled)
{
    auth.AddGoogle(AuthEndpoints.GoogleScheme, o =>
    {
        o.ClientId = google.ClientId!;
        o.ClientSecret = google.ClientSecret!;
        o.SignInScheme = AuthEndpoints.ExternalScheme;
        o.CallbackPath = "/signin-google";
        o.ClaimActions.MapJsonKey("email_verified", "email_verified");
        o.AccessDeniedPath = "/login?error=google_cancelled";
    });
}
builder.Services.AddAuthorization();

var keysPath = config["DataProtection:KeysPath"];
var dp = builder.Services.AddDataProtection().SetApplicationName("QuizTrainer");
if (!string.IsNullOrWhiteSpace(keysPath)) dp.PersistKeysToFileSystem(new DirectoryInfo(keysPath));

builder.Services.Configure<ForwardedHeadersOptions>(o =>
{
    o.ForwardedHeaders = ForwardedHeaders.XForwardedFor | ForwardedHeaders.XForwardedProto | ForwardedHeaders.XForwardedHost;
    // The app is only reachable through the reverse proxy (Caddy / tunnel), so trust whatever forwards to it.
    o.KnownIPNetworks.Clear();
    o.KnownProxies.Clear();
    o.ForwardLimit = null;
});

builder.Services.AddScoped<SessionService>();
builder.Services.AddScoped<SettingsService>();
builder.Services.AddScoped<AccountService>();
builder.Services.AddScoped<AttemptService>();

var app = builder.Build();

app.UseForwardedHeaders();

// When App__PublicUrl is set, trust it over whatever the proxy chain reports (needed for OAuth redirect URIs).
var publicUrl = config["App:PublicUrl"];
if (Uri.TryCreate(publicUrl, UriKind.Absolute, out var publicUri))
{
    app.Use((ctx, next) =>
    {
        ctx.Request.Scheme = publicUri.Scheme;
        ctx.Request.Host = publicUri.IsDefaultPort ? new HostString(publicUri.Host) : new HostString(publicUri.Host, publicUri.Port);
        return next();
    });
}

app.UseDefaultFiles();
app.UseStaticFiles(new StaticFileOptions
{
    OnPrepareResponse = ctx =>
    {
        var path = ctx.Context.Request.Path.Value ?? "";
        ctx.Context.Response.Headers.CacheControl = path.StartsWith("/assets/")
            ? "public, max-age=31536000, immutable" // hashed file names
            : "no-cache"; // index.html, sw.js, manifest: always revalidate
    },
});

app.UseAuthentication();
app.UseAuthorization();

app.MapGet("/api/health", () => Results.Ok(new { status = "ok" }));
app.MapAuth();
app.MapStudent();
app.MapAdminContent();
app.MapAdminUsers();
app.Map("/api/{**rest}", () => Api.NotFound("Unknown API endpoint"));
app.MapFallbackToFile("index.html", new StaticFileOptions
{
    OnPrepareResponse = ctx => ctx.Context.Response.Headers.CacheControl = "no-cache",
});

await InitializeDatabaseAsync(app);
await app.RunAsync();
return 0;

static async Task InitializeDatabaseAsync(WebApplication app)
{
    var log = app.Services.GetRequiredService<ILogger<Program>>();
    for (var attempt = 1; ; attempt++)
    {
        try
        {
            using var scope = app.Services.CreateScope();
            var db = scope.ServiceProvider.GetRequiredService<AppDbContext>();
            await db.Database.MigrateAsync();
            await scope.ServiceProvider.GetRequiredService<AccountService>().SeedAsync();
            return;
        }
        catch (Exception ex) when (attempt < 30)
        {
            log.LogWarning("Database is not ready yet ({Message}), retrying in 2 s…", ex.Message);
            await Task.Delay(TimeSpan.FromSeconds(2));
        }
    }
}

public partial class Program;
