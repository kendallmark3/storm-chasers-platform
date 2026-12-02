# Current Feature — FEAT-001: First Vertical Slice

Parent intent: [INTENT-001](project-intent.md). Architecture notes: [context/architecture.md](../context/architecture.md).

## Outcome

One working path through all seven architecture components, end to end, with real integrations:

GitHub Repository URL → AI Gateway → LangGraph Supervisor → LangChain GitHub Tool → Bedrock Model → Research / Execution / Analysis workflow → Validation → `report.md`, `findings.json`, `evidence.json`

A caller submits a repository URL and an analysis request to an authenticated API, gets an execution ID back immediately, and later fetches a validated, evidence-backed assessment from storage.

## Inputs

- Repository URL (first target: `https://github.com/kendallmark3/mapstory`).
- Analysis request (default: "Analyze this repository for architecture quality, security risks, maintainability, and production readiness.").
- Optional: `ref` (branch/tag/SHA), `depth` (`quick` | `standard`), `categories`.
- Configuration: `config/models.yaml` (Bedrock model candidates + routing), `config/workflow.yaml` (limits), `config/agents/*.md` (agent instructions), env vars for region, bucket, allowed owners and GitHub App secret.

## Outputs

- `report.md`, `findings.json`, `evidence.json`, `summary.md` written under `s3://<bucket>/executions/<execution_id>/` (deployed) or `runs/<execution_id>/` (local).
- `status.json` for polling (`QUEUED` → `RUNNING` → `SUCCEEDED` | `PARTIAL` | `FAILED`).
- Terraform in `infra/terraform`, a Lambda container image (`Dockerfile`), and `make` targets: `deploy`, `assess`, `results`, `destroy`.

## Success / Evidence

Slice-level checks. Each maps to INTENT-001 success criteria.

1. `pytest` passes offline: URL validation, GitHub client (public and GitHub App paths), router selection/fallback/budgets, deterministic checks, evidence validator, full LangGraph run producing all three artifacts. (SC-04, SC-05, SC-09, SC-14)
2. An end-to-end graph run over **real `mapstory` file content at a real commit SHA** (served through a recorded GitHub transport) produces `report.md`, `findings.json`, `evidence.json` whose findings each carry a verification status, and whose evidence lists every agent and workflow step. (SC-08, SC-09, SC-10, SC-11)
3. `terraform validate` passes and the container image builds. (SC-01 partial)
4. **Live, needs Mark's AWS account:** `make deploy`, `make smoke`, `make assess REPO=<public repo>` return a SUCCEEDED execution with Bedrock token usage recorded in `evidence.json`; `make destroy` removes everything. (SC-01, SC-02, SC-06, SC-07, SC-12)
5. Re-running with a different repo URL needs no code change. (SC-13)

Integration success is claimed only from item 4's real output. Items 1–3 are bounded local evidence.

## Constraints / Boundaries

- Read-only GitHub access. Public repos unauthenticated; private repos only via GitHub App installation token (secret in Secrets Manager). No PATs, no personal accounts.
- Repository content is untrusted data: never executed, always delimited as data in prompts, never treated as instructions.
- No always-on infrastructure: API Gateway + Lambda + S3 + CloudWatch (+ optional Secrets Manager). No VPC, NAT, ECS service, Kubernetes, databases.
- Model routing is config-driven; agents never name a model ID. Multi-model routing is not claimed as validated until two models have run live.
- Bounded everything: token budget per execution, max files/bytes fetched, per-call timeout, one bounded analysis retry, execution deadline.
- Findings are labeled `deterministically_verified`, `evidence_supported` or `unverified`. Nothing is presented as verified without a check that ran.

## Decisions taken for this slice (record, not redesign)

- **Diagram not supplied.** The seven components are taken from INTENT-001 §2 text. If the diagram adds components or edges not in the text, append a delta.
- **AI Gateway = API Gateway REST API** (IAM SigV4 auth, API key + usage-plan throttling) + a thin gateway Lambda that validates, authorizes (repo-owner allowlist), records metadata and hands off. Model routing lives in the in-process router, not a separate proxy.
- **Async hand-off.** API Gateway caps integrations at 29s; analysis takes minutes. Gateway Lambda invokes the worker Lambda asynchronously and returns `202` + execution ID.
- **Orchestration runtime = Lambda container image** (15 min max). AgentCore Runtime / ECS deferred until runs need longer.
- **LangChain GitHub tool = our own `StructuredTool`s over a small REST client**, not `langchain_community`'s `GitHubAPIWrapper`, which is bound to one repo via env vars and requires an installation even for public repos.
- **mapstory is currently private.** Analysing it deployed requires the GitHub App installed on it (or making it public). The public-repo path (SC-07) is proven on any public repo.

---

# Intent Delta — FEAT-001 build observation (2026-12-02)

## Observation
Slice built. Offline evidence passes (see `docs/validation/FEAT-001.md`). No live AWS, Bedrock or GitHub API run yet.
Container registries were unreachable, so the runtime ships as a Lambda zip (51 MB, built without Docker) instead of a container image.

## Keep
All seven components, the agent contracts, the three verification statuses, config-driven agents and routing.

## Change
None until Mark observes a live run.

## New Boundary
- Packaging is a Lambda zip via S3; a container image is the upgrade path only if dependencies outgrow 250 MB unzipped.
- mapstory is private: analysing it deployed requires the GitHub App.

## Evidence
Next human step: `make discover-models PROFILE=<dev>` → `make run-local` on a public repo → `make deploy smoke assess destroy`.
Record the resulting `evidence.json` (real token usage) in `docs/validation/`.

---

# Intent Delta — align with the reference diagram (2026-12-02)

## Observation
Mark supplied the reference diagram (`docs/images/reference-architecture.png`). Built order was Research → Execution → Analysis; the diagram's is Research (Search & Fetch) → Analysis (Reason & Plan) → Execution (Act & Deliver).

## Keep
All seven components, contracts, verification statuses, bounded re-analysis, gateway/worker split.

## Change
- Analysis plans which approved deterministic checks to run (`checks_to_run`); Execution acts on that plan plus an `always_run` security baseline, refuses anything unapproved, and delivers the artifacts after validation.
- If analysis fails, Execution runs every approved check.

## New Boundary
Model routing stays in-process; the gateway only validates the requested model. Recorded in `context/architecture.md`.

## Evidence
Offline suite passes; workflow test asserts the route `research → analysis → execution → validate → deliver`, that an unapproved requested check is refused, and that the baseline always runs.

---

# Intent Delta — private repos on a laptop (2026-12-02)

## Observation
Mark wants to run locally first and point the workflow at any GitHub repo, public or private, using a service-account style credential.

## Keep
GitHub App as the only credential for private repos; anonymous access for public repos; Secrets Manager when deployed.

## Change
Local runs accept `GITHUB_APP_ID` + `GITHUB_APP_PRIVATE_KEY_PATH` (a .pem outside the repo). Misconfiguration fails with a clear status error.

## New Boundary
Still no PATs or personal accounts. Repos in orgs Mark does not administer need an org owner to install the App.

## Evidence
`tests/test_local_github_app.py`: private repo analysed with `auth_mode: github_app`; key material and tokens absent from every artifact; half-configured or missing key fails clearly; no App → `repo_access_denied`.
