# QuizTrainer

Self-hosted web app for drilling English mistakes with multiple-choice tests.
The admin imports tests from JSON and edits them in the UI; students take tests in a browser
or as an installed PWA on iPhone, including offline.

Spec: [Notion — Spec: QuizTrainer](https://app.notion.com/p/speaking-lab/QuizTrainer-426702d96b5381ac92e2f0135ba50da0)

## Stack

| Part | Tech |
|---|---|
| Backend | ASP.NET Core (.NET 10) minimal APIs, EF Core + Npgsql, ASP.NET Core Identity, Google OAuth |
| Database | PostgreSQL 17 |
| Frontend | React 19 + Vite + TypeScript, React Router, TanStack Query, Dexie (IndexedDB), react-i18next, vite-plugin-pwa (Workbox) |
| Deploy | One container (API + static frontend) + PostgreSQL + backup container, Docker Compose |

```
MultiChoiceTest/
├─ src/QuizTrainer.Api/        backend (Auth/, Domain/, Data/, Import/, Endpoints/, Services/)
├─ tests/QuizTrainer.Tests/    xUnit: import validation & upsert, export round-trip, scoring, attempt sync
├─ web/                        React PWA (src/quiz/engine.ts = quiz logic, src/sync = offline queue)
├─ samples/                    example test files
├─ tools/convert-legacy-quiz.mjs   converts the older english_errors_quiz.json format
├─ backup/backup.sh            daily pg_dump loop
├─ Dockerfile, docker-compose.yml, .env.example
```

## Run with Docker

```powershell
copy .env.example .env      # then edit: POSTGRES_PASSWORD, PUBLIC_URL, INITIAL_ADMIN_*, GOOGLE_*
docker compose up -d --build
```

The app listens on `127.0.0.1:8080` (change `APP_BIND` / `APP_PORT`). Put it behind Caddy:

```caddyfile
quiz.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

HTTPS is required in production: the service worker (offline mode) and Google sign-in do not work over plain HTTP
(except on `localhost`). The app honours `X-Forwarded-*` headers; additionally set `PUBLIC_URL` so OAuth redirect URIs
are built correctly behind a tunnel that rewrites the host.

### Configuration (environment variables)

| Variable | Meaning |
|---|---|
| `POSTGRES_PASSWORD` | Database password (required) |
| `PUBLIC_URL` | Public HTTPS URL, e.g. `https://quiz.example.com` |
| `INITIAL_ADMIN_EMAIL` | This account gets the Admin role. If empty, the first registered user becomes Admin |
| `INITIAL_ADMIN_PASSWORD` | Optional: creates the admin account on startup |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Optional Google sign-in. Authorized redirect URI: `${PUBLIC_URL}/signin-google` |
| `BACKUP_DIR`, `BACKUP_KEEP`, `BACKUP_HOUR`, `TZ` | Backups: host folder, number of dumps to keep (14), hour of day |

Inside the container the same settings are `ConnectionStrings__Default`, `App__PublicUrl`, `InitialAdmin__Email`, …

### Google OAuth setup

Google Cloud Console → APIs & Services → Credentials → *Create OAuth client ID* (Web application).
Authorized JavaScript origin: `https://quiz.example.com`; redirect URI: `https://quiz.example.com/signin-google`.
A Google account with the same (verified) email as an existing password account is linked to it.

## Backups and restore

The `backup` service writes `quiztrainer_YYYY-MM-DD_HHMM.dump` (pg_dump custom format) to `BACKUP_DIR` once a day
and keeps the newest 14. To restore:

```powershell
docker compose stop app
docker compose cp .\backups\quiztrainer_2026-01-31_0300.dump db:/tmp/restore.dump
docker compose exec db pg_restore -U quiztrainer -d quiztrainer --clean --if-exists --no-owner /tmp/restore.dump
docker compose start app
```

To restore into a fresh server: `docker compose up -d db`, run the two restore commands above, then `docker compose up -d`.

Tests can also be exported from the admin panel (one JSON per test, or ZIP per group / everything).

## Test file format (import / export)

One file = one test; the group is chosen in the UI. See `samples/prepositions-week-1.json`.

```json
{
  "version": 1,
  "key": "prepositions-week-1",
  "title": "Prepositions: Week 1",
  "description": "",
  "settings": { "shuffleQuestions": true, "shuffleOptions": true },
  "questions": [
    {
      "key": "depend-on",
      "type": "single",
      "text": "It depends ___ the weather.",
      "options": [{ "number": 1, "text": "on" }, { "number": 2, "text": "of" }],
      "correct": [1],
      "explanation": "depend on — always with on"
    }
  ]
}
```

* `key`: `a-z 0-9 -`, unique within the group; re-importing a file with the same key updates the test.
* `type`: `single` (exactly one correct number, default) or `multiple` (at least one).
* 2–10 options with unique `number ≥ 1`; `correct` lists option numbers.
* Any error rejects the whole file with paths such as `questions[3] (depend-on).correct: no option with number 5`
  (indexes are zero-based). Unknown fields are ignored with a warning.
* Re-import: test fields are overwritten; questions are matched by `key` — updated (options replaced), added,
  or removed from the test (soft delete). Question order follows the file. Attempt history is kept.
* Export produces the same format; importing an exported file changes nothing.

Older files in the `english_errors_quiz.json` format can be converted:

```powershell
node tools/convert-legacy-quiz.mjs english_errors_quiz.json samples/english-errors-personal.json english-errors-personal
```

## How offline works

* The service worker precaches the app. Every time the app opens online, all published tests are downloaded into IndexedDB.
* Tests run entirely on the client. An unfinished attempt is saved locally after every answer (pause / resume).
* Finished attempts go to a local queue and are sent to `POST /api/attempts` when the server is reachable
  (on app start, on reconnect, on returning to the app and every 30 s). The attempt id is a client UUID, so re-sending is idempotent.
* Header badges show *Offline* and the number of unsent attempts.
* Sessions: an HttpOnly cookie holds a random token (only its hash is stored). It lives 365 days since the last use and is
  renewed on use, so users stay signed in; an explicit sign-out or revocation by an admin ends it. Being offline never signs anyone out.

## Development

Backend (needs .NET 10 SDK and a local PostgreSQL, or use only the db container: `docker compose up -d db` with a published port):

```powershell
dotnet run --project src/QuizTrainer.Api --urls http://localhost:5080
dotnet test
dotnet ef migrations add <Name> -p src/QuizTrainer.Api -o Data/Migrations
```

Without a local .NET 10 SDK the same commands run in the SDK image:

```powershell
docker run --rm -v "${PWD}:/src" -w /src mcr.microsoft.com/dotnet/sdk:10.0 dotnet test
```

Frontend (proxies `/api` to `http://localhost:5080`, override with `BACKEND_URL`):

```powershell
cd web
npm install
npm run dev
npm test
npm run icons   # regenerate PWA icons
```

## Notes / limits

* Admin features work online only.
* Password reset by email is not implemented yet (admin resets passwords in *Admin → Users*).
* Correct answers are part of the downloaded test data (needed for offline feedback), so this is a training tool, not an exam system.
