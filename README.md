# Storm Chasers — Multi-Agent Enterprise AI Platform

![Multi-Agent Enterprise AI Platform reference architecture](docs/images/reference-architecture.png)

Give it a GitHub repository URL and an analysis request. A LangGraph Supervisor coordinates Research, Execution and
Analysis agents (LangChain tools, Amazon Bedrock models), a validator checks every finding against the repository at
a pinned commit, and you get back `report.md`, `findings.json` and `evidence.json`.

Built with Intent-Driven Engineering from [`intent-drive-starter`](https://github.com/kendallmark3/intent-drive-starter).
Project intent: [`intent/project-intent.md`](intent/project-intent.md) (INTENT-001). Next work: [`intent/next-intents.md`](intent/next-intents.md). Current slice:
[`intent/current-feature.md`](intent/current-feature.md) (FEAT-001). Architecture: [`context/architecture.md`](context/architecture.md).
Security: [`context/security.md`](context/security.md).

```
URL → AI Gateway (API GW + IAM + usage plan) → worker Lambda
    → LangGraph: supervisor → research (search & fetch: GitHub tools)
                 → analysis (reason & plan: retriever + Bedrock) → execution (act: planned checks)
                 → validate (↺ analysis once if evidence weak) → execution (deliver)
    → S3: report.md · findings.json · evidence.json · summary.md
```

## Every finding says how far to trust it

| Status | Meaning |
|---|---|
| `deterministically_verified` | Produced by a deterministic check (tree listing, Dockerfile parse, masked secret pattern). |
| `evidence_supported` | AI assessment whose quoted evidence was found in the cited file at the analysed commit. The judgement is still the model's. |
| `unverified` | Missing, wrong or fabricated evidence. Needs human review. |

## Prerequisites

- Python 3.12, Terraform ≥ 1.6, AWS CLI, `zip`. No Docker.
- An AWS dev profile that can deploy (Lambda, API Gateway, S3, IAM, Secrets Manager) and call Bedrock.
- Bedrock model access for the default model (`claude-sonnet` in `config/models.yaml`) in your region.

## Commands

```bash
make install                         # dev dependencies
make test                            # offline suite (no AWS/GitHub)

# 1. Prove model access, then run once locally against real GitHub + Bedrock
make discover-models PROFILE=dev     # writes config/available-models.json (1-token probe per model)
make run-local PROFILE=dev REPO=https://github.com/pallets/itsdangerous DEPTH=quick

# 2. Deploy, smoke test, assess, view, destroy
make deploy  PROFILE=dev             # builds build/lambda.zip, terraform apply
make smoke   PROFILE=dev             # GET /health, signed
make assess  PROFILE=dev REPO=https://github.com/<owner>/<public-repo>   # waits, downloads to runs/<id>/
make results PROFILE=dev ID=<execution_id>
make logs    PROFILE=dev
make destroy PROFILE=dev             # removes everything, bucket contents included
```

### Start and stop whenever you want

```bash
make up   PROFILE=dev     # deploy everything (~2-3 min)
make down PROFILE=dev     # destroy everything, then list anything still tagged for this project
make inventory PROFILE=dev  # tag listing can lag a few minutes after down
```
Nothing costs money while it sits idle, but `down` leaves zero resources. It deletes the artifact bucket and
the GitHub App secret too (the secret has no recovery window, so `up` can recreate it straight away; re-run the
`put-secret-value` step after). Terraform state lives in `infra/terraform/terraform.tfstate` on your machine
(git-ignored): keep that folder, or `down` cannot find what `up` created.

Your IAM user/role needs the `invoke_policy_arn` policy (Terraform output) to call the API.
Options: `infra/terraform/variables.tf` (allowed owners, token budget, rate limits, concurrency, budget alert).

## Private repositories: the GitHub App is the service account

No personal access tokens and no personal accounts (INTENT-001). Private repos are read through a GitHub App that
you install on the repos or orgs you want analysed. Each run gets a short-lived token scoped to one repository,
read-only.

**Create the App once** (GitHub → Settings → Developer settings → GitHub Apps → New GitHub App):
- Name: anything, e.g. `storm-chasers-reader`. Homepage URL: the repo URL. Webhook: **untick Active**.
- Repository permissions: **Contents: Read-only**, **Metadata: Read-only**. Nothing else.
- Create it, note the **App ID**, then **Generate a private key** (downloads a `.pem`). Keep it outside the repo.
- **Install App** → choose the account or org → *Only select repositories* (or all). For an org you don't
  administer, an org owner has to approve the install.

**On your Mac (no AWS needed for GitHub access):**
```bash
export GITHUB_APP_ID=123456
export GITHUB_APP_PRIVATE_KEY_PATH=~/keys/storm-chasers-reader.pem
make run-local PROFILE=<your-profile> REPO=https://github.com/kendallmark3/mapstory
```
Public repos keep working anonymously; the App is only used when a repo is not public. `evidence.json` records
`auth_mode: github_app`. Keys, JWTs and tokens never appear in logs or artifacts (tested).

**Deployed:** `terraform apply -var enable_github_app=true`, then store the same credentials in Secrets Manager:
```bash
python3 -c 'import json,os,sys;print(json.dumps({"app_id":os.environ["GITHUB_APP_ID"],"private_key":open(os.path.expanduser(os.environ["GITHUB_APP_PRIVATE_KEY_PATH"])).read()}))' > /tmp/gh-app.json
aws secretsmanager put-secret-value --secret-id "$(terraform -chdir=infra/terraform output -raw github_app_secret_arn)" --secret-string file:///tmp/gh-app.json
rm /tmp/gh-app.json
```

## Configuration without code changes

- `config/agents/*.md` — each agent's responsibility, inputs, output schema, tool permissions, constraints, success
  criteria, error handling and prompt templates. Execution checks are enabled/disabled in `execution.md`.
- `config/models.yaml` — Bedrock models, prices for cost estimates, per-task routing. Enable a second model after
  `make discover-models` shows it `invocable`; pick per request with `"model": "<key>"`.
- `config/workflow.yaml` — file/byte/token limits, retries, deadline, depth presets.

## API

`POST /assessments` `{"repo_url": "...", "request": "...", "ref": null, "depth": "standard", "categories": null, "model": null}` → `202 {"execution_id"}`
`GET /assessments/{execution_id}` → status; when finished, 15-minute download links and the summary.
`GET /health`.

## Intent-Driven Engineering files

`intent/`, `context/`, `agents/`, `skills/`, `hooks/`, `templates/` come from the starter. `hooks/pre-implement.sh`
gates work on an intent with Outcome and Success / Evidence, and runs in CI.
