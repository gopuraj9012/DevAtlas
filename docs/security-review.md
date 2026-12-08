# Security review: migration runner and AI paths

Phase 6.6, December 2026. Scope: everything the migration assistant does on the DevAtlas machine (copying, rewriting, building and running a customer's code) and everything it sends to an AI provider. The rest of DevAtlas (sign-in, roles, import) was reviewed in earlier phases and is only mentioned where the runner depends on it.

## Threat model

| Who | Could try to |
|---|---|
| A repository's content (a malicious or compromised legacy codebase) | Escape the migration branch through paths or links, run code when built, smuggle instructions into AI prompts |
| An AI provider's answer (wrong, or steered by text in the code it was shown) | Add code that runs processes, deletes files or calls out when the app is smoke-tested |
| A signed-in engineer or maintainer | Use runner or replay endpoints beyond their role, read tokens, point replays at internal hosts |
| Someone on the network | Reach MongoDB or the API directly |

## How the runner works

1. A maintainer starts a run for a plan. Only codebases imported from a folder under `LOCAL_IMPORT_ROOTS` can be run.
2. The source is **copied** into `MIGRATION_WORKSPACE/<run>` and committed on a new branch. The user's working copy is never edited.
3. Steps rewrite files inside that copy and write new projects to `src.net10/`.
4. `dotnet build`, the smoke test and the generated tests run in the copy.
5. A pull request is opened only when a maintainer presses the button.

## Findings and fixes in this phase

| # | Finding | Risk | Fix | Test |
|---|---|---|---|---|
| 1 | Work item paths come from the plan and were joined to the branch folder without a check. A path like `../Other/x.csproj` or `C:/…` would let a step rewrite files outside the branch. | High | `runner.inside(base, rel)` rejects absolute paths, drive letters, UNC paths and `..`, and resolves links before comparing. `apply_steps` drops such work items and logs "Skipped work items whose path leaves the solution folder". | `test_hardening.py::test_inside`, `test_apply_steps_skips_paths_outside` |
| 2 | Scaffolding walked each project folder and copied every file, following symbolic links. A link in a repository (`Content/site.css -> C:/Users/…/secrets`) would copy that file into `src.net10` and then into a pull request. | High | The scaffold walk skips links; the run snapshot copy ignores them too. | `test_scaffold_does_not_follow_links` (skipped where the OS does not allow creating links) |
| 3 | The Remoting step named its output folder after `<AssemblyName>`, which comes from the repository. `..\..\Evil` would write outside `src.net10`. | Medium | The name is reduced to letters, digits, `.`, `-` and `_`, without leading dots. | `test_remoting_name_is_a_folder` |
| 4 | AI answers were used as they came back. An answer, possibly steered by comments in the method it was given, could add `Process.Start`, `File.Delete` or an `HttpClient` call, which then runs in the smoke test on this machine. | High | `ai.introduced_risk` compares the answer with the original: an answer that uses a risky API (processes, run-time code loading, native calls, registry or environment, file deletion, network, scripts) the original did not is discarded. The method keeps its TODO and the run lists it under "AI answer not used". A translation of an API the original already used is still accepted. | `test_introduced_risk`, `test_ai_answer_with_new_risk_is_not_used` |
| 5 | Large solutions (5,000+ files) took over a minute to scaffold, holding a run slot. | Low (availability) | Each file is read once, folders are created once, projects are scaffolded in parallel (8 threads). 71 s to 13 s. | `test_large_solution.py` (import, code map and plan budgets) |

## Controls confirmed in place

**Source and paths**
- Local import and the runner work only under `LOCAL_IMPORT_ROOTS`; Git imports can be limited with `GIT_ALLOWED_HOSTS`.
- Zip uploads are read in memory, never unpacked to disk; imports are capped at 6,000 files and 14 million characters.
- The runner works on a copy. Its branch is pushed only when a maintainer asks for a pull request.

**Processes**
- Every `subprocess` call (git, dotnet, the analyzer, the browser for screenshots) passes an argument list. None uses `shell=True`, so file and branch names cannot inject commands.
- Builds, tests, the smoke run and the analyzer have time limits; the smoke-tested app is killed with its child processes when the test ends.

**AI**
- Off by default. It needs a provider chosen by an owner **and** an owner's opt-in for that codebase.
- One method or procedure per request. Connection strings and secret-looking assignments are masked first (`ai.mask`).
- Answers are parsed for one method body; anything else in the answer is dropped. Finding 4 adds the risk check.
- AI-written code is marked for review in the code and in the run.
- "Ask the codebase" sends no source code at all.

**Network**
- Replays and screenshots go only to localhost or `PARITY_ALLOWED_HOSTS` (`parity.check_target`), with redirects off.
- Recorded traffic is masked (cookies, authorization headers, tokens, personal data) before it is stored.
- Gateway keys and System.Web adapter keys are generated for the user to put in configuration; they are never written to repository files.

**Secrets**
- Tokens are read only from `backend/.env`, sent only to their own host, and never logged or returned. The integrations endpoint returns booleans.
- Report connection settings found in code (`SetDatabaseLogon`) are masked in the reports inventory.
- `.env` is in `.gitignore`.

**Access**
- Runner, plan and export endpoints need maintainer; AI opt-in, settings and gateway approval need owner; the server enforces it (403), not only the UI.
- Every run, export, pull request and gateway switch is in the audit log.

**Deployment**
- MongoDB and the API bind to `127.0.0.1` by default.

## Remaining risks (accepted, with what to do)

1. **Building runs the repository's code.** `dotnet build` and NuGet restore execute MSBuild targets, analyzers and source generators from the repository and its packages. The smoke test and `dotnet test` run the app and its tests, including AI-written code. This is inherent in migrating code.
   *Do:* list only trusted folders in `LOCAL_IMPORT_ROOTS`; run the API under a low-privilege account with no access beyond the import roots and the workspace; use an internal NuGet feed if your policy needs one.
2. **The AI risk check is a pattern list.** Obfuscated code (reflection by string, aliases) can get past it. It catches the plain cases; review still matters.
   *Do:* keep AI off for codebases you do not trust; review "AI-assisted" methods in the pull request.
3. **Replays skip TLS certificate checks** (`verify=False`) because test environments often use development certificates. Only allowed hosts are reached, but a network attacker between DevAtlas and that host could read or change replay traffic.
   *Do:* keep `PARITY_ALLOWED_HOSTS` to test hosts on your own network.
4. **Tokens are long-lived secrets in a file.**
   *Do:* restrict `backend/.env` to the service account, use the smallest scopes (admin guide section 2), and set expiries.
5. **`JWT_SECRET` and the demo accounts** must be changed and blanked before sharing; the API cannot tell a shared install from a laptop.
6. **No sandbox.** Builds and smoke tests run as the API's account, not in a container. A container or VM per run would contain finding-class 1 problems we have not found; it is a candidate for a later phase.

## Verdict

With findings 1 to 4 fixed, the runner cannot be steered by repository content to write outside its branch or copy files from elsewhere, and AI answers cannot add risky APIs the original did not have. The main remaining exposure is that migrating code means building and running it; the admin guide's account and folder rules are how to contain that.
