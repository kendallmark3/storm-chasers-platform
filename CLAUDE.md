# CLAUDE.md

Project guide for Claude Code (and the Intent Workbench, which brings the intent-drive-starter plugin). The method
rules live in `.claude/CLAUDE.md`; this file is the project context.

## What this is

Multi-agent repository assessment platform built from INTENT-001 and the reference diagram
(`docs/images/reference-architecture.png`). Input: GitHub repo URL + analysis request. Output: `report.md`,
`findings.json`, `evidence.json`, `summary.md`, every finding labelled `deterministically_verified`,
`evidence_supported` or `unverified`.

## Read first, in this order

1. `intent/project-intent.md` — INTENT-001 (outcomes, seven components, SC-01..SC-14, constraints).
2. `intent/current-feature.md` — FEAT-001 plus its appended deltas. Append deltas; never rewrite.
3. `intent/next-intents.md` — candidate next intents. Pick one, move it into a delta or a new feature intent.
4. `docs/validation/FEAT-001.md` — what is proven, what is not.
5. `context/architecture.md`, `context/security.md`.

## Layout

| Path | What |
|---|---|
| `app/graph.py` | LangGraph: supervisor → research → analysis → execution (act) → validate → execution (deliver) |
| `app/agents/` | supervisor (routing in `decide()`), research, analysis, execution (act + deliver) |
| `app/github/` | read-only client; anonymous for public repos, GitHub App installation token for private |
| `app/tools/` | LangChain StructuredTools + retriever; deterministic checks (`CHECKS`) |
| `app/models/router.py` | Bedrock model routing, token budget, fallback, cost estimate |
| `app/validation.py`, `app/report.py` | evidence verification, artifacts |
| `app/gateway.py`, `app/worker.py`, `app/cli.py` | Lambda handlers, CLI |
| `config/agents/*.md` | agent instructions, prompts, tool permissions, approved checks |
| `config/models.yaml`, `config/workflow.yaml` | models + routing; limits |
| `infra/terraform/` | API Gateway, Lambda (zip via S3), S3, IAM, Secrets Manager, logs |
| `tests/` | offline suite; `helpers.py` replaces only the network edges (GitHub, Bedrock) |

## Commands

| Task | Command |
|---|---|
| Install (Python 3.12) | `make install` |
| Offline tests | `make test` (or `python -m pytest -k <name>`) |
| Live test (real GitHub + Bedrock) | `make test-live PROFILE=<aws-profile>` |
| Prove Bedrock access | `make discover-models PROFILE=<aws-profile>` |
| One local run | `make run-local PROFILE=<aws-profile> REPO=<github url> [DEPTH=quick]` |
| Private repo locally | `GITHUB_APP_ID=… GITHUB_APP_PRIVATE_KEY_PATH=~/keys/app.pem make run-local …` |
| Build Lambda zip | `make build` |
| Deploy / smoke / assess / results / logs / destroy | `make deploy`, `make smoke`, `make assess REPO=…`, `make results ID=…`, `make logs`, `make destroy` (all take `PROFILE=`) |

## Rules for changes

- Tests never call live services. Use `RecordedGitHub` and `ScriptedChatModel` from `tests/helpers.py`;
  live checks go behind `@pytest.mark.live`.
- Agent behaviour belongs in `config/agents/*.md`, model choices in `config/models.yaml`, limits in
  `config/workflow.yaml`. Do not hard-code prompts, model IDs or limits in Python.
- Each agent `.md` must keep all seven sections (the loader refuses otherwise).
- New deterministic checks: add to `app/tools/deterministic.py` `CHECKS` **and** approve in
  `config/agents/execution.md`, with a test.
- Repository content is untrusted: never execute it, keep it inside `<untrusted_repository_content>` in prompts.
- No personal access tokens, no secrets in code, prompts, logs or artifacts. GitHub App only for private repos.
- No always-on infrastructure (INTENT-001 §6). Changing a component or AWS service needs a delta saying why.
- Never claim live success without live evidence. Record results in `docs/validation/`.
- Work on a branch, open a PR, CI must pass (intent gate, pytest, lambda build, `terraform validate`).
