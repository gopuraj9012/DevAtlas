# DevAtlas admin guide

For the person who installs and runs DevAtlas for a team. The README covers a developer's local setup; this guide covers running it for others, the settings that matter, and the migration assistant's extra needs.

## 1. Install

DevAtlas is three parts on one machine: MongoDB, the Python API and the React frontend.

| Part | How | Listens on |
|---|---|---|
| MongoDB 7 | `docker compose up -d` (volume `devatlas_mongo_data`) | `127.0.0.1:27017` only |
| API | `backend/.venv`, `python -m uvicorn server:app --host 127.0.0.1 --port 8000` | `127.0.0.1:8000` |
| Frontend | `npm run build` in `frontend`, then serve `frontend/dist` and proxy `/api` to the API | your reverse proxy |

Keep MongoDB and the API on loopback and put a reverse proxy with TLS (IIS, nginx, Caddy) in front of the frontend and `/api`. Set `CORS_ORIGINS` to the address people use.

For the migration assistant the machine also needs: git, the .NET 10 SDK, and the Roslyn analyzer built once with `dotnet build -c Release tools/DevAtlas.Analyzer`. **Migration assistant → This machine** shows what is missing.

Run the API under its own low-privilege Windows account (not an administrator). It runs `git`, `dotnet build`, `dotnet test` and the generated apps (see the [security review](security-review.md)), so give that account read access to the import roots, write access to `MIGRATION_WORKSPACE` and nothing else.

## 2. Settings (`backend/.env`)

Copy `backend/.env.example` to `backend/.env`. Never commit `.env`. Restart the API after a change.

**Core**

| Variable | What it does |
|---|---|
| `MONGO_URL`, `DB_NAME` | Database. Default `mongodb://127.0.0.1:27017`, `devatlas`. |
| `CORS_ORIGINS` | Comma-separated browser origins allowed to call the API. |
| `JWT_SECRET` | Signs sign-in tokens. **Must** be a long random value; changing it signs everyone out. |
| `BOOTSTRAP_OWNERS` | Emails promoted to owner at startup while no active owner exists. |
| `DEMO_EMAIL`, `DEMO_PASSWORD`, `DEMO_ENGINEER_EMAIL`, `DEMO_ENGINEER_PASSWORD` | Local demo accounts. **Blank all four** before anyone else can reach DevAtlas, then delete the demo users (README). |

**Importing code**

| Variable | What it does |
|---|---|
| `GITHUB_TOKEN` | Private GitHub repositories; a fine-grained token with *Contents: read* is enough for import. |
| `BITBUCKET_USERNAME` + `BITBUCKET_APP_PASSWORD`, or `BITBUCKET_TOKEN` | Bitbucket Cloud (and Data Center with `BITBUCKET_SERVER_URL`). |
| `GIT_HTTP_USERNAME`, `GIT_HTTP_TOKEN` | Any https Git host. |
| `GIT_ALLOWED_HOSTS` | Hosts the Git URL import may clone from. Set it in production. |
| `LOCAL_IMPORT_ROOTS` | `;`-separated folders a maintainer may import a local solution from. Empty turns local import (and the runner) off. Only list folders you trust: building a solution runs its MSBuild files. |
| `DEVATLAS_ANALYZER`, `ROSLYN_DISABLED`, `ROSLYN_TIMEOUT` | Roslyn analyzer location, off switch, and time limit per analysis (default 600 s). |

**Migration assistant**

| Variable | What it does |
|---|---|
| `MIGRATION_WORKSPACE` | Where migration branches are copied and built. Default `~/.devatlas/migrations`. |
| `PARITY_ALLOWED_HOSTS` | Hosts (besides localhost) that replays and screenshots may call. |
| `PARITY_BROWSER` | A browser for page screenshots when Playwright is not installed. |
| `DEVATLAS_PUBLIC_URL` | DevAtlas's address as the generated YARP gateway sees it. |

**AI providers** (all optional)

| Variable | What it does |
|---|---|
| `ANTHROPIC_API_KEY` | Claude. |
| `GEMINI_API_KEY` | Gemini. |
| (none) | Ollama: set its address in **Admin → Settings**; nothing leaves your network. |

**Pull requests and backlog export** (all optional; used only when a maintainer presses the button)

| Variable | Scope it needs |
|---|---|
| `GITHUB_TOKEN` | *Contents* and *Pull requests: read & write* on the repositories you migrate. |
| `AZURE_DEVOPS_TOKEN` | PAT with *Code: read & write* (pull requests) and *Work Items: read & write* (Boards). |
| `BITBUCKET_TOKEN` or app password | *Repositories: write* and *Pull requests: write*. |
| `BITBUCKET_SERVER_URL` | Your Bitbucket Data Center address; only that host is treated as Bitbucket Server. |
| `JIRA_URL` + `JIRA_EMAIL` + `JIRA_API_TOKEN` (Cloud) or `JIRA_TOKEN` (Data Center) | Create issues in the chosen project. `JIRA_URL` must be https. |

Use a service account for these tokens, give each the smallest scope above, and set an expiry. The API never shows tokens: **GET /api/migration/integrations** reports only whether each is set.

## 3. People and roles

- Three roles: engineer (everyone), maintainer (content and imports), owner (Admin screen). See the README table.
- The first owner comes from `BOOTSTRAP_OWNERS`. After that, owners manage roles, deactivation, invite links, sign-up policy, session length and import sources in **Admin**.
- Changing a role or deactivating someone signs them out at once. Owners cannot change their own role.
- Moving a gateway route to the new app needs two people: a maintainer requests, a different owner approves.

## 4. AI in the migration assistant

AI is **off by default** at two levels, and both must be on before any source code is sent:

1. An owner picks a provider in **Admin → Settings** (Claude, Gemini or Ollama).
2. An owner switches AI on for one codebase on that codebase's plan.

When on, the code-behind and classic ASP converters send **one method or procedure at a time**, after masking connection strings and secret-looking assignments (`password = "..."`, keys, tokens). Token use is recorded on the run.

An AI answer is **not used** when it brings in a risky API the original code did not use: starting processes, loading code at run time, native calls, registry or environment changes, deleting files, opening network connections, or running scripts. The method keeps its TODO and the run shows "AI answer not used: …" so a person handles it. AI-written code is always marked for review and runs only in the smoke test and `dotnet test` on this machine.

"Ask the codebase" is separate: it sends names, signatures, paths and short doc excerpts, never source code.

## 5. Large solutions

Measured on a 52-project, 5,175-file synthetic solution (`tests/test_large_solution.py` runs it):

| Step | Time on a developer laptop |
|---|---|
| Import and code map | about 15 s |
| Code map pages, migration plan generation | under 1 s each |
| Scaffold the .NET 10 projects | about 13 s (was 71 s) |
| Other runner steps | under 5 s each |

Limits: an import takes at most 6,000 files and 14 million characters; split bigger estates by solution or folder.

Scaffolding is limited by file opening, and on Windows real-time antivirus scanning makes each open cost 2 to 8 ms. For large estates:

- Exclude `MIGRATION_WORKSPACE` from real-time scanning (Defender: *Virus & threat protection → Exclusions → Add a folder*), or put it on a **Dev Drive**, which scans asynchronously.
- Keep the workspace on a local SSD, not a network share.
- Delete old migration branches from the workspace when their pull request has merged.

## 6. Backups, audit and upgrades

- **Backup:** `docker exec devatlas-mongo mongodump --db devatlas --archive > devatlas.archive`. Restore with `mongorestore --archive`. Back up `backend/.env` separately and keep it secret.
- **Audit:** every admin change, plan change, run, export, pull request and gateway switch is in the `audit` collection and on **Admin → Audit log**. Keep it in your backups.
- **Upgrade:** stop the API, `git pull`, `pip install -r requirements.txt`, `npm install && npm run build`, rebuild the analyzer, start the API. Startup adds new indexes and settings; existing data is kept.

## 7. Troubleshooting

| Symptom | Check |
|---|---|
| "Local import is off" | `LOCAL_IMPORT_ROOTS` is empty or the folder is not under it. |
| Runner says the .NET 10 SDK or analyzer is missing | **Migration assistant → This machine**; `dotnet --list-sdks`. |
| Pull request button says the token is missing | The variable for that host (section 2) and an API restart. |
| Replay refuses a URL | Add the host to `PARITY_ALLOWED_HOSTS`. |
| Scaffold or build very slow | Antivirus exclusion or Dev Drive (section 5). |
| Everyone signed out | `JWT_SECRET` changed, or session length shortened in Admin. |
| Run log: "Skipped work items whose path leaves the solution folder" | A project path in the plan points outside the repository; it is skipped on purpose. |
| Run shows "AI answer not used" | Expected: the AI added a risky API (section 4). Finish that method by hand. |
