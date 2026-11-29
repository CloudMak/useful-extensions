using Microsoft.AspNetCore.Identity.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore;
using QuizTrainer.Api.Domain;

namespace QuizTrainer.Api.Data;

public class AppDbContext(DbContextOptions<AppDbContext> options)
    : IdentityDbContext<ApplicationUser, ApplicationRole, Guid>(options)
{
    public DbSet<Group> Groups => Set<Group>();
    public DbSet<Test> Tests => Set<Test>();
    public DbSet<Question> Questions => Set<Question>();
    public DbSet<Option> Options => Set<Option>();
    public DbSet<Attempt> Attempts => Set<Attempt>();
    public DbSet<UserSession> Sessions => Set<UserSession>();
    public DbSet<AppSetting> Settings => Set<AppSetting>();

    protected override void OnModelCreating(ModelBuilder b)
    {
        base.OnModelCreating(b);

        b.Entity<ApplicationUser>(e =>
        {
            e.Property(x => x.DisplayName).HasMaxLength(200);
            e.Property(x => x.Language).HasMaxLength(10);
        });

        b.Entity<UserSession>(e =>
        {
            e.HasIndex(x => x.TokenHash).IsUnique();
            e.HasIndex(x => x.UserId);
            e.Property(x => x.TokenHash).HasMaxLength(100);
            e.Property(x => x.UserAgent).HasMaxLength(500);
            e.HasOne(x => x.User).WithMany().HasForeignKey(x => x.UserId).OnDelete(DeleteBehavior.Cascade);
        });

        b.Entity<Group>(e =>
        {
            e.Property(x => x.Title).HasMaxLength(200).IsRequired();
        });

        b.Entity<Test>(e =>
        {
            e.Property(x => x.Key).HasMaxLength(100).IsRequired();
            e.Property(x => x.Title).HasMaxLength(300).IsRequired();
            // Keys are unique among live tests of a group; soft-deleted tests keep their key for history.
            e.HasIndex(x => new { x.GroupId, x.Key }).IsUnique().HasFilter("\"IsDeleted\" = false");
            e.HasOne(x => x.Group).WithMany(g => g.Tests).HasForeignKey(x => x.GroupId).OnDelete(DeleteBehavior.Restrict);
        });

        b.Entity<Question>(e =>
        {
            e.Property(x => x.Key).HasMaxLength(200).IsRequired();
            e.HasIndex(x => new { x.TestId, x.Key }).IsUnique().HasFilter("\"IsDeleted\" = false");
            e.HasOne(x => x.Test).WithMany(t => t.Questions).HasForeignKey(x => x.TestId).OnDelete(DeleteBehavior.Cascade);
        });

        b.Entity<Option>(e =>
        {
            e.HasIndex(x => new { x.QuestionId, x.Number }).IsUnique();
            e.HasOne<Question>().WithMany(q => q.Options).HasForeignKey(x => x.QuestionId).OnDelete(DeleteBehavior.Cascade);
        });

        b.Entity<Attempt>(e =>
        {
            e.Property(x => x.Id).ValueGeneratedNever();
            e.Property(x => x.TestTitle).HasMaxLength(300);
            e.Property(x => x.AnswersJson).HasColumnType("jsonb");
            e.HasIndex(x => new { x.UserId, x.FinishedAt });
            e.HasIndex(x => x.TestId);
            e.HasOne(x => x.User).WithMany().HasForeignKey(x => x.UserId).OnDelete(DeleteBehavior.Cascade);
            e.HasOne(x => x.Test).WithMany().HasForeignKey(x => x.TestId).OnDelete(DeleteBehavior.Restrict);
        });

        b.Entity<AppSetting>(e =>
        {
            e.HasKey(x => x.Key);
            e.Property(x => x.Key).HasMaxLength(100);
        });
    }
}
