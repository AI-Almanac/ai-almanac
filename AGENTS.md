# AGENTS.md

Repository guidance for coding agents working in `ai-almanac`.

`ai-almanac` is a local-first benchmarking, multi-model blending, and seasonal forecast platform for AI weather and climate models. One Python package serves the SvelteKit web UI, FastAPI backend, database (SQLite locally, Cloud SQL Postgres in shared deployments), and job runners (local managed Pixi environments and Modal). The same codebase deploys to GCP Cloud Run (`staging` and `prod`).

## Git and PR workflow

- `main` is the production branch (pushes deploy `prod`).
- `develop` is the integration branch and base for new work (pushes deploy `staging`; PRs required).
- Start work on a feature branch off `develop`:

  ```bash
  git checkout develop && git pull
  git checkout -b <branch-name>
  ```

- For parallel agent worktrees with isolated ports and `AI_ALMANAC_DATA_DIR`, run `scripts/agent-worktree.sh <name>` on the host and start the dev server with `set -a && . ./.env.agent && set +a && pixi run dev`.
- Before committing or opening a PR, run the full check and test gates (or `scripts/agent-verify.sh` in restricted environments):

  ```bash
  pixi run check
  pixi run test
  ```

- `pixi run install-hooks` (once per clone) enables staged-file lint/format checks on commit and `check` + `test` on push.
- Before pushing substantive frontend work, including frontend-only PRs, run the local code-review skill against `REVIEW.md`. Include tests and unchanged callees reached by new interactions. Record omissions explicitly and finish them before calling the review complete.

## Agents in a delete-protected sandbox (Cowork)

Delete-protected sandboxes allow file creation and modification in the repo mount but never `unlink`, so native mutating `git` commands strand `.lock` files that block git for everyone. When running inside such a sandbox, use the repo helpers instead of native mutating `git`:

- **Worktree setup (host-only)**: Ask the human to run `scripts/agent-worktree.sh <name>` (`--base <ref>` to override `develop`, `--repair <path>` to fix sandbox-written gitdir pointers, `--list`, `--remove <name>`). It creates `../ai-almanac-<name>`, copies `.env`, and writes `.env.agent` with isolated ports and `AI_ALMANAC_DATA_DIR`. Start the dev server with:

  ```bash
  set -a && . ./.env.agent && set +a && pixi run dev
  ```

- **Stage, commit, and inspect**:

  ```bash
  scripts/cowork-git.sh add <paths...>
  scripts/cowork-git.sh commit -m "<message>"
  scripts/cowork-git.sh status | diff | log | show | branch
  ```

  `checkout`, `merge`, `rebase`, `pull`, and `push` must run natively on the host.
- **Verify**: `scripts/agent-verify.sh` (`--python`, `--web`, `--quiet`) runs the real `pixi` gate when available and falls back to running every reachable check, exiting non-zero on failure and listing anything that requires a host run.
- **Hand off**: When host-side `git push` / `gh pr create` are unreachable from the sandbox, leave a runnable script and a PR body rather than prose instructions.

## Development and tooling

- **Pixi** manages Python environments and tasks in this repository. Never use `uv` to run or add packages here.
  - Runtime dependency: `pixi add --pypi <package>`
  - Dev dependency: `pixi add --pypi --feature dev <package>`
  - Frontend dependency: `npm` from `web/` (requires Pixi's Node 26)
- `pixi run dev` starts SvelteKit (`http://localhost:5173`) and FastAPI (`http://localhost:8765`, configured via `VITE_API_URL` in dev; production serves the static SPA build same-origin from the Python wheel).
- **Generated API types**: `web/src/lib/api-types.gen.ts` is generated from the OpenAPI schema. Never edit it by hand — after changing backend routes or schemas, run `pixi run generate-api-types` and commit the updated file.
- **Lockfiles** (`pixi.lock`, `uv.lock`, `web/package-lock.json`) are tool-owned; never edit them manually.

## Repository layout

- `src/ai_almanac/`: local-first Python package and CLI
- `src/ai_almanac/server/`: FastAPI API, SQLite/Postgres persistence, job supervision, workspace ledger
- `src/ai_almanac/server/config/`: packaged model, region, season, onset-rule, and assistant ruleset defaults
- `src/ai_almanac/envs/`: managed local Pixi runtimes (benchmark, blending, forecast, sandbox)
- `packages/ai-almanac-tools/`: shared data-source and sandbox helper package bundled into the wheel
- `web/`: SvelteKit frontend
- `modal/`: Modal apps (benchmark, blending, seasonal forecasts)
- `terraform/`: OpenTofu configuration for the GCP deployment
- `deploy/`, `compose*.yaml`: container deployment and local compose variants
- `testdata/`: compact NetCDF and JSON test fixtures
- `docs/`, `DEVELOPMENT.md`: design and contributor documentation

## Architecture and correctness invariants

- **Reuse before building.** Search installed dependencies, shared components, utilities and their tests for an existing solution. Explain the concrete gap before introducing another implementation or dependency. Prefer extending one path over maintaining two.
- **Bound repeated work.** Trace common interactions through reactive updates to rendering and I/O. Count work at representative sizes, including hidden or offscreen content. Verify resource cleanup after switching views. Exercise substantial interaction changes in a browser and distinguish measurements from source estimates.
- **One-version rollback compatibility**: Deploys run migrations before routing traffic, and Modal apps (`modal/`) plus OpenTofu (`terraform/`) deploy separately from the Cloud Run image. Database migrations, stored job-config JSON, DB settings keys, container entrypoints/env vars, and built-in region retirements (remove from `regions.yaml` first; delete DB rows in a later release — see `docs/sdlc/rollback.md`) must work with both the previous and new code.
- **SQLite vs. Postgres**: Local dev and CI run SQLite; `staging` and `prod` run Postgres. Avoid dialect-specific SQL and watch integer widths (`BIGINT` for byte counts/sizes) and type affinity.
- **Validate at the boundary, keep internal errors opaque**:
  - Parse and validate all job configurations at the UI and submit boundary so a job reaching Modal never fails due to bad user config.
  - Bare `ValueError` or `ValidationError` must never escape a router as a `500`; return a `422` with a clear message.
  - Internal runner crashes (OOMs, engine errors, bugs) must store one plain user-facing sentence while keeping stack traces and details inside the collapsible run log.
- **Data sources and authorization**:
  - `data_sources` is a pointer-only registry (`gs://` prefix or local directory, validated at registration). Do not introduce upload machinery or YAML/env-var dataset seeding.
  - Forecast archives link explicitly to live models via `metadata.forecast_model_id` (`forecast_models.yaml` IDs are stored contracts — never rename or delete linked IDs).
  - User-registered data sources and jobs are private; admin-registered sources are shared; `visibility='example'` jobs are public (including to anonymous visitors). Every query and route on user-scoped resources must enforce authorization.

## Domain and product UX conventions

- **User mental model, not internal names**: User-facing UI copy, routes, assistant replies, and prompts must use user domain concepts rather than internal package names (e.g., prefer *"Benchmark settings"* over *"ROMP options"*, keeping `Romp*` names strictly at integration adapters).
- **Job IDs are internal**: Never display job UUIDs in the UI, write them in assistant replies, or paste them into prompts. Resolve and reference runs by human-readable run name.
- **Workspace UX**:
  - The workspace is the unified home for workflows: factor needed views/forms into panels or dialogs inside the workspace rather than linking out to legacy pages.
  - The AI assistant is first-class but **always optional**: every workflow must have a direct UI control, wide tables/figures open on the stage rather than inline in chat, and the assistant column must remain collapsible.
- **Study areas over region keys**: Treat regions as optional attributes, never primary keys for new features and never user-created. Spatial selection uses study areas (`FocusBox | FocusUnits`) and dataset `spatial_bounds` overlap.
- **Time and onset conventions**:
  - Blend/forecast onset lead bins: `day d = issue + d`, `week 1 = issue + 1..7` (`day_0` is excluded), `week 4 = issue + 22..28`, `later = issue + 29` onward (`web/src/lib/onset.ts`).
  - Model initialization weekdays use Python numbering: Monday is `0`, Sunday is `6`.

## Security

- Never read, copy, echo, or commit secrets: `.env`, `web/.env`, `~/.config/gcloud/`, `~/.aws/`, `~/.ssh/`, service-account JSONs, `.pem` files, or Secret Manager values.
- Pin GitHub Actions in `.github/workflows/` to full commit SHAs with a `# vX` version comment, and never interpolate untrusted event inputs directly into `run:` shell blocks.
- Before pushing changes touching `src/ai_almanac/server/`, `terraform/`, `.github/`, `modal/`, or `deploy/`, run a code and security review against `REVIEW.md`.
