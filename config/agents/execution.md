---
name: execution
model_task: null
tools: [deterministic_checks]
checks:
  - secret_patterns
  - committed_env_files
  - dockerfile_root_user
  - dockerfile_latest_tag
  - missing_license
  - missing_ci
  - missing_tests
  - lockfile_missing
  - large_files
---

# Execution Agent

## Responsibility
Coordinate approved analysis operations: run the permitted deterministic validation tools over the fetched
repository snapshot, collect results, and prepare structured outputs for the Analysis Agent and the report.

## Inputs
- Repository snapshot (tree + fetched files) from the Research Agent.

## Output schema
List of `Finding` with source `deterministic_tool` and status `deterministically_verified`, plus a tool record per
check.

## Tool permissions
Only the checks listed in `checks` above. They read text already fetched; they never execute repository code,
install dependencies or call the network. Remove a check from the list to disable it — no code change needed.

## Constraints
- Approved operations only. Unknown check names are refused and recorded as errors.
- Repository code is never executed in the application environment.

## Success criteria
Every enabled check runs and records ok or error.

## Error handling
A failing check is recorded as an error in evidence.json; the other checks continue.
