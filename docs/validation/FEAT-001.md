# FEAT-001 validation record — 2026-12-02

Built and checked in a cloud workspace without AWS credentials. Network: PyPI and GitHub git only;
api.github.com, Bedrock, container registries and the Terraform binary were not reachable.

## Results by Success / Evidence line

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | Offline suite | **Pass**: 47 passed, 1 skipped (live) after the diagram alignment and local GitHub App support; on Python 3.12.13 with pinned `requirements.txt` | `docs/validation/FEAT-001-pytest.txt`; `.venv/bin/python -m pytest` exit 0 |
| 2 | Graph over real mapstory content | **Pass**: real files at real commit `92928328e258135d3d3c9f6f1440396ffd700f99`, served by the recorded GitHub transport. Status SUCCEEDED, 16 files / 58,632 bytes read, 20 GitHub requests, 6 agents/roles in evidence, all 3 verification statuses present | `tests/test_workflow.py::test_workflow_on_real_mapstory_content` (needs a local clone; set `MAPSTORY_CLONE`) |
| 3a | Lambda bundle | **Pass**: `scripts/build_lambda.sh` built a 51 MB zip (146 MB unzipped, 5,953 files). Unzipped on Python 3.12: `/health` → 200 and `POST /assessments` → 202 through the real handler | command output in session |
| 3b | `terraform validate` | **Pass** in GitHub Actions (hashicorp/aws v6.74.0): "Success! The configuration is valid." CI also ran the suite: 41 passed, 2 skipped (live + local-clone mapstory test) | [CI run 46956865928](https://github.com/kendallmark3/storm-chasers-platform/actions/runs/46956865928) |
| 4 | Live deploy, Bedrock, public repo, destroy | **Not run**: no AWS credentials here | **Human**: `make discover-models`, `make run-local`, `make deploy smoke assess destroy` |
| 5 | Rerun on another repo without code change | **Pass** (offline) | `test_rerun_on_other_repo_needs_no_code_change` |

The scripted model in tests (`tests/helpers.py`) stands in for Bedrock **only at the network edge**. It answers
through real tool-call messages, so LangChain structured-output parsing, routing, budgets and fallback run for real.
It deliberately returns one fabricated finding per run; the validator labels it `unverified` (tested).
**No Bedrock call has been made yet.** Token counts in offline runs are scripted (1,000 in / 200 out per call).

## What the deterministic checks found in mapstory @ 92928328 (fact, not model output)

- No CI pipeline definition in the tree (no `.github/workflows`, GitLab CI, Jenkinsfile, CircleCI, CodeBuild).
- No LICENSE / COPYING file at the root.
- Dockerfile final stage sets a non-root user (check passed); no `.env` committed; no secret patterns in the 16 files read.

## Open gaps → next intent candidates

1. Live proof (SC-01, 02, 06, 07, 11, 12) on Mark's AWS account. `make run-local` first: it is cheaper to debug.
2. mapstory is private: GitHub App setup needed to analyse it deployed (SC-03 private path is tested offline only).
3. Multi-model routing: only `claude-sonnet` enabled. Enable a second model after `discover-models --probe` and run
   the same repo with `"model"` set to compare. Do not claim multi-model validation before that.
4. Bedrock model IDs in `config/models.yaml` are assumptions until `discover-models` confirms them for the region.
5. Reference diagram was not available; component mapping follows INTENT-001 text.
6. Content-scanning checks only cover fetched files (≤ 40). A full-tree secret scan would need a bounded clone in an
   isolated runtime: a separate intent.
