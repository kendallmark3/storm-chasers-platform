# Architecture

INTENT-001's seven components, mapped to what is built. Reference diagram (Likhith Venkata):

![Multi-Agent Enterprise AI Platform reference architecture](../docs/images/reference-architecture.png)

```
caller (SigV4 + x-api-key)
   │
   ▼
[1] AI Gateway ─ API Gateway REST (IAM auth, usage plan: rate/burst/quota)
   │            └ gateway Lambda: validate URL, owner allowlist, model choice, metadata → status.json (QUEUED)
   │  async Lambda invoke (Event), 202 + execution_id
   ▼
worker Lambda (python3.12, 15 min max)
   │
[2] LangGraph StateGraph ──────────────────────────────────────────────────────────┐
   │   supervisor ⇄ research ⇄ analysis ⇄ execution(act) ⇄ validate → execution(deliver)
   │   (supervisor = LLM intent planning + deterministic conditional routing)      │
   │                                                                                │
[3] LangChain: StructuredTools (github_load_repository, github_read_file),          │
   │   BaseRetriever (RepoRetriever), ChatPromptTemplate from Markdown,             │
   │   with_structured_output(Pydantic) for every agent output                      │
   │                                                                                │
[5] ModelRouter: task → candidates (requires, strategy, availability) → fallback ─┤
[4] Amazon Bedrock via langchain-aws ChatBedrockConverse (inference profiles)       │
[6] config/agents/*.md, config/models.yaml, config/workflow.yaml                    │
[7] validation.py: deterministic / evidence_supported / unverified; bounded retry  ─┘
   │
   ▼
S3 executions/<id>/ report.md findings.json evidence.json summary.md status.json
CloudWatch Logs (JSON, 14 days)   Secrets Manager (GitHub App, optional)
```

## Component map

| # | Component | Code | Notes |
|---|---|---|---|
| 1 | AI Gateway | `infra/terraform/api.tf`, `app/gateway.py` | IAM SigV4 authentication, API key + usage plan rate limits, owner allowlist authorization, per-request model choice validated against enabled models, caller metadata recorded. |
| 2 | LangGraph orchestration | `app/graph.py`, `app/agents/*.py`, `app/runtime.py` | `GraphState` is the explicit contract between agents. `supervisor.decide()` is a pure, tested routing function; every decision is logged to `evidence.json → workflow_route`. |
| 3 | LangChain | `app/tools/github_tools.py`, `app/agents/config.py`, `app/models/router.py` | Tools, retriever, prompt templates, structured output, Bedrock chat model. LangGraph owns flow; LangChain is the toolkit. |
| 4 | Amazon Bedrock | `app/models/router.py: bedrock_factory` | Converse API. `make discover-models` lists models/profiles and proves access with a 1-token call. |
| 5 | Multi-LLM routing | `app/models/router.py`, `config/models.yaml` | Per-task candidates, `ordered`/`cheapest`/`fastest`, capability requirements, availability from discovery, fallback on access/throttle errors, token budget, cost estimate. Only `claude-sonnet` is enabled until another model is proven. |
| 6 | Prompt and agent configuration | `config/agents/*.md` | Each file has Responsibility, Inputs, Output schema, Tool permissions, Constraints, Success criteria, Error handling, then `## Prompt: <name>` templates. The loader refuses files missing a section. Tool permissions are enforced from front matter. |
| 7 | Execution, validation, feedback | `app/tools/deterministic.py`, `app/validation.py`, `app/report.py` | Execution Agent runs approved checks from `execution.md`. Validator checks every AI quote against the fetched file at the pinned commit. Low evidence ratio → one bounded re-analysis with feedback. |

## Agents

| Agent | Model task | Tools | Produces |
|---|---|---|---|
| Supervisor | `plan` | none | `WorkflowPlan`; routing decisions |
| Research (Search & Fetch) | `select_files`, `research` | `github_load_repository`, `github_read_file` | `RepoSnapshot` (pinned SHA, tree, files), `ResearchSummary` |
| Analysis (Reason & Plan) | `analysis` | `repo_retriever` | `AnalysisResult`: draft findings with quotes + `checks_to_run` plan |
| Execution (Act & Deliver) | none (deterministic) | approved checks only | Act: deterministic `Finding`s for the planned checks + `always_run` baseline; refused requests recorded. Deliver: the four artifacts |
| Validator (component 7) | none | — | `ValidationReport`; sends weak analysis back once |

## Decisions against the diagram

- **Agent order follows the diagram.** Research → Analysis → Execution. Analysis decides which approved checks to
  run; Execution runs them (Act) and, after validation, writes the artifacts (Deliver). Validation sits between Act
  and Deliver because a successful agent response is not a validated result (INTENT-001 §2, component 7).
- **Model routing is split across the gateway and the worker.** The diagram draws Model Routing inside the AI
  Gateway. Here the gateway validates a requested model against enabled models, and the router in the worker
  selects per task. A standalone routing proxy (e.g. a LiteLLM service) would be always-on infrastructure, which
  INTENT-001 §6 rules out for this experiment. Revisit if several applications must share one routing policy.
- **Gateway observability** is CloudWatch Logs (structured JSON), API Gateway metrics and `evidence.json`. Access
  logging and tracing are deferred.

## Why these AWS services (minimum sufficient)

| Need | Choice | Idle cost |
|---|---|---|
| Authenticated entry point, rate limits | API Gateway REST (IAM + usage plan) | none |
| Orchestration runtime | Lambda (zip, python3.12) | none |
| Long runs vs 29s API limit | async Lambda invoke + polling | none |
| Artifacts + status | S3 (30-day expiry) | storage only |
| Secrets | Secrets Manager, only when `enable_github_app=true` | ~$0.40/month |
| Logs | CloudWatch Logs, 14-day retention | storage only |

Deferred until needed: Step Functions, DynamoDB, AgentCore Runtime / ECS (runs > 15 min), X-Ray, a VPC.
Rejected: Kubernetes, microservices, always-on containers, NAT gateways.

## Packaging decision

Lambda zip built by `scripts/build_lambda.sh` with `pip --platform manylinux2014_x86_64` (no Docker, no ECR).
Bundle: 51 MB zipped / 146 MB unzipped, under the 250 MB limit, uploaded through S3. A container image is the
upgrade path if dependencies outgrow the zip limit.
