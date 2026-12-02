---
name: execution
model_task: null
tools: [deterministic_checks]
# Approved operations. The Analysis Agent may request any of these; nothing else runs.
checks:
  secret_patterns: Masked scan of fetched text for credential patterns (AWS keys, private keys, tokens, assignments).
  committed_env_files: .env files tracked in the git tree.
  dockerfile_root_user: Final Dockerfile stage without a non-root USER.
  dockerfile_latest_tag: Base images without a version tag or using :latest.
  missing_license: No LICENSE/COPYING at the repository root.
  missing_ci: No CI pipeline definition in the tree.
  missing_tests: No test directories or test-named files.
  lockfile_missing: package.json without a lockfile beside it.
  large_files: Files over 5 MB in the git tree.
# Run on every execution regardless of the plan (security baseline).
always_run: [secret_patterns, committed_env_files]
---

# Execution Agent (Act & Deliver)

## Responsibility
Act on the Analysis Agent's plan: run the approved deterministic checks it requested (plus the always-run
security baseline) over the fetched repository snapshot and collect the results. After validation, deliver:
assemble report.md, findings.json, evidence.json and summary.md.

## Inputs
- Repository snapshot (tree + fetched files) from the Research Agent.
- `checks_to_run` from the Analysis Agent's plan.
- The validation report (for delivery).

## Output schema
Act: list of `Finding` with source `deterministic_tool` and status `deterministically_verified`, plus a tool record
per check run or refused. Deliver: the four artifacts.

## Tool permissions
Only the checks listed in `checks` above. Delivery writes the four artifacts and nothing else. Checks read text already fetched; they never
execute repository code, install dependencies or call the network. Remove a check from the list to disable it; no
code change is needed.

## Constraints
- Approved operations only. A requested check that is not in `checks` is refused and recorded.
- `always_run` checks run even when the plan omits them.
- If there is no plan (analysis failed), run every approved check.
- Repository code is never executed in the application environment.

## Success criteria
Every planned and baseline check runs and records ok or error; refused requests are visible in evidence.json.

## Error handling
A failing check is recorded as an error in evidence.json; the other checks continue.
