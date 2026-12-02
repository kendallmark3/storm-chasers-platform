---
description: Start Progressive Intent work in the current project. Use at the beginning of a feature, or the first time this plugin is used in a repository.
argument-hint: "[the outcome you want]"
---

# Start
Get from a stated outcome to something the human can observe.

The outcome, if given: $ARGUMENTS

1. If `intent/current-feature.md` does not exist in the project, create it from `${CLAUDE_PLUGIN_ROOT}/templates/feature-template.md`.
2. Write the human's Outcome and Success / Evidence into it in their words. Ask only for what is missing from those two. Delete the other sections unless the human gave real inputs, outputs, or boundaries.
3. Run `bash "${CLAUDE_PLUGIN_ROOT}/hooks/pre-implement.sh"` from the project root. Code edits are blocked until it passes.
4. Read repository state and determine the smallest useful delta. Then build it against evidence:
   - Baseline: run the existing relevant checks first. Record failures that already exist as baseline facts, not as regressions from this change.
   - New behavior: define or identify a meaningful check for it and, when feasible, run it before building; it should fail. If it already passes, strengthen it or say why it does not show the change. If running it first is not feasible, say why.
   - Build the delta and run the relevant checks again; baseline checks should stay green.
   - If a check fails because of the change, make one fix using its actual output and re-run. If it still fails, stop and show the human the evidence and the blocker.
   - Never weaken, delete, or rewrite a check just to get a green result.
5. Show the human the result and ask: continue or stop. Feedback goes to the progressive-intent skill.
