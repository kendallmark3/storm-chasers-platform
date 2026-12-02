# Security

## Access to the platform
- API Gateway methods require IAM SigV4 (`authorization = AWS_IAM`) **and** an API key (usage plan throttling and
  a daily quota). Grant callers the `storm-chasers-invoke` managed policy (Terraform output `invoke_policy_arn`).
- `allowed_repo_owners` restricts which GitHub owners a deployment may analyse.

## Access to GitHub
- Public repositories: anonymous REST metadata calls; file bodies from `raw.githubusercontent.com` at the pinned SHA.
- Private repositories: GitHub App only. The worker reads `{app_id, private_key}` from Secrets Manager, signs a
  9-minute JWT, and mints an installation token scoped to **one repository** with `contents:read` and
  `metadata:read`. No personal access tokens, no personal accounts, no write scopes.
- Set the secret value outside Terraform so the key never lands in state:
  `aws secretsmanager put-secret-value --secret-id <arn> --secret-string file://github-app.json`

## Untrusted repository content
- Never executed, built or installed. The Execution Agent's checks only read text already fetched.
- Wrapped in `<untrusted_repository_content>` in every prompt; every system prompt starts with a preamble that
  says it is data, not instructions. The fixture repo contains a prompt-injection line to keep this honest.
- Repo paths are only ever used if they exist in the pinned tree; URLs are validated by a strict regex.
- Secret-pattern matches are masked in reports and findings.

## IAM (least privilege)
- Gateway role: its log group, `s3:Get/PutObject` on `executions/*`, `lambda:InvokeFunction` on the worker only.
- Worker role: its log group, `s3:Get/PutObject` on `executions/*`, `bedrock:InvokeModel*` on foundation models and
  this account's inference profiles, `secretsmanager:GetSecretValue` on the one secret (only when enabled).
- The runtime never uses personal credentials. `aws_profile` is only for running Terraform from a laptop.

## Logging
- JSON logs with execution ID, agent, step, model, tokens, duration. A redaction filter strips GitHub tokens,
  private key headers and bearer tokens from messages and stack traces.
