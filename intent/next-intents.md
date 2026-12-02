# Next Intents

Candidates found while building FEAT-001. Pick one per cycle, write it as a delta in
`intent/current-feature.md` (or a new feature intent when it is large), build the smallest useful change, observe,
then continue or stop. Ordered by what unblocks the most.

| ID | Intent | Why now | Success / Evidence | Maps to |
|---|---|---|---|---|
| NI-01 | **First live run on Bedrock** (local) | Nothing has called a real model yet | `make discover-models` shows the default model `invocable`; `make run-local` on a public repo returns SUCCEEDED or PARTIAL with real token usage; `evidence.json` committed to `docs/validation/` | SC-06, SC-07, SC-11 |
| NI-02 | **First AWS deployment** | Gateway, IAM and async hand-off are unproven | `make deploy`, `make smoke` 200, `make assess` SUCCEEDED, `make destroy` leaves no resources; outputs recorded | SC-01, SC-02, SC-10, SC-12 |
| NI-03 | **Review real AI findings** | Validator checks quotes exist, not that judgements are right | Human reviews every finding from NI-01; false positives and misses recorded; prompt or check deltas raised | SC-09 |
| NI-04 | **GitHub App on a private repo** (mapstory) | Private path tested only against a simulated GitHub | App created read-only and installed; `run-local` on mapstory with `auth_mode: github_app`; no key or token in any artifact | SC-03 |
| NI-05 | **Second model, prove routing** | Only `claude-sonnet` enabled | A second model `invocable`, enabled, same repo run with `"model": "<key>"`; both runs' `evidence.json` compared (findings, tokens, cost, latency) | Component 5 |
| NI-06 | **Label test fixtures** | Self-run flagged `tests/fixtures/` as real problems | Findings under fixture/test paths are tagged `context: test_fixture` and reported separately; test proves it | SC-09 |
| NI-07 | **Add a LICENSE** | Repo is public without a license | LICENSE chosen by Mark; `missing_license` check no longer fires on this repo | — |
| NI-08 | **Full-tree secret scan in isolation** | Content checks only cover fetched files (≤ 40) | Bounded clone in an isolated, permission-restricted runtime; no repo code executed; design delta approved first | INTENT-001 §3 |
| NI-09 | **Gateway observability** | Only Lambda logs and API metrics today | API Gateway access logs (and optionally tracing) with documented cost; request ID joins gateway and worker logs | Component 1 |

Out of scope until an intent says otherwise: executing repository code, write access to GitHub, always-on
services, a standalone routing proxy.
