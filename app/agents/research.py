"""Research Agent: pins the commit, reads key files through LangChain GitHub tools, summarises the repo."""
from __future__ import annotations

import posixpath
import re
import time

from app.agents.config import load_agent
from app.contracts import FileSelection, ResearchSummary, ToolRecord
from app.github.client import is_probably_binary
from app.runtime import GraphState, Runtime, now_iso, step
from app.tools.github_tools import build_github_tools

SKIP_DIRS = re.compile(r"(^|/)(node_modules|vendor|dist|build|target|\.git|\.venv|__pycache__|coverage|\.next)/")
SKIP_FILES = re.compile(r"(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|\.min\.(js|css)|\.map|\.lock)$")
CI = re.compile(r"^\.github/workflows/.+\.ya?ml$")
FILES_CHAR_BUDGET = 120_000


def candidate_paths(tree: list[str]) -> list[str]:
    return [p for p in tree if not SKIP_DIRS.search(p) and not SKIP_FILES.search(p) and not is_probably_binary(p)]


def baseline_paths(tree: list[str], always: list[str]) -> list[str]:
    wanted = {a.lower() for a in always}
    picks = [p for p in tree if posixpath.basename(p).lower() in wanted and p.count("/") <= 2
             and not SKIP_DIRS.search(p)]
    picks += [p for p in tree if CI.match(p)]
    picks.sort(key=lambda p: (p.count("/"), p))
    return list(dict.fromkeys(picks))


def render_files(files: dict, budget: int = FILES_CHAR_BUDGET) -> str:
    out, used = [], 0
    for path, f in files.items():
        if not f.content:
            continue
        body = "\n".join(f"{i}: {ln}" for i, ln in enumerate(f.lines(), 1))
        chunk = f'<file path="{path}">\n{body}\n</file>'
        if used + len(chunk) > budget:
            chunk = chunk[: max(0, budget - used)] + "\n[truncated for context budget]\n</file>"
        out.append(chunk)
        used += len(chunk)
        if used >= budget:
            break
    return "\n".join(out)


def make_research(rt: Runtime):
    cfg = load_agent("research")
    tools_all = build_github_tools(rt.session, rt.settings.limits.max_tree_entries)
    tools = {k: v for k, v in tools_all.items() if k in cfg.tools}  # enforce tool permissions

    def research(state: GraphState) -> dict:
        req, plan = state["request"], state["plan"]
        t0, started = time.monotonic(), now_iso()
        records: list[ToolRecord] = []
        rt.session.on_tool = lambda name, ok, detail: records.append(
            ToolRecord(tool=name, agent="research", ok=ok, detail=detail))
        steps, errors = [], []

        # 1. pin the commit and list the tree
        try:
            tools["github_load_repository"].invoke({"repo_url": req.repo_url, "ref": req.ref})
        except Exception as exc:  # noqa: BLE001
            return {"fatal": True, "research_done": True, "tools": records,
                    "errors": [f"research.load_repository: {getattr(exc, 'code', type(exc).__name__)}: {exc}"],
                    "steps": [step("load_repository", "research", t0, started, "error", exc)]}
        snap = rt.session.snapshot
        steps.append(step("load_repository", "research", t0, started,
                          detail=f"{snap.repo.full_name}@{snap.commit_sha} files={len(snap.tree)}"))

        # 2. baseline files
        for p in baseline_paths(snap.tree, cfg.meta.get("always_read", [])):
            if not rt.session.budget_left():
                break
            tools["github_read_file"].invoke({"path": p})

        # 3. model-selected files
        t1, s1 = time.monotonic(), now_iso()
        remaining = rt.settings.limits.max_files - len(snap.files)
        if remaining > 0:
            cands = candidate_paths(snap.tree)
            listing = "\n".join(f"{p} ({snap.tree_sizes.get(p, 0)})" for p in cands[:2000])
            try:
                msgs = cfg.prompt("select_files").format_messages(
                    focus=plan.focus, categories=", ".join(plan.categories), repository=snap.repo.full_name,
                    commit_sha=snap.commit_sha, languages=snap.languages, already_read=", ".join(snap.files) or "none",
                    tree=listing, limit=remaining)
                sel = rt.router.structured("research", "select_files", msgs, FileSelection)
                valid = [p for p in sel.paths if p in snap.tree_sizes and p not in snap.files][:remaining]
                for p in valid:
                    if not rt.session.budget_left():
                        break
                    tools["github_read_file"].invoke({"path": p})
                steps.append(step("select_files", "research", t1, s1, detail=f"selected={len(valid)}"))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"research.select_files: {type(exc).__name__}: {exc}")
                steps.append(step("select_files", "research", t1, s1, "error", exc))

        # 4. summarise
        t2, s2 = time.monotonic(), now_iso()
        layout = sorted({p.split("/")[0] + ("/" if "/" in p else "") for p in snap.tree})[:60]
        summary = None
        try:
            msgs = cfg.prompt("summarize").format_messages(
                repository=snap.repo.full_name, commit_sha=snap.commit_sha, description=snap.description or "none",
                languages=snap.languages, layout=", ".join(layout), files=render_files(snap.files))
            summary = rt.router.structured("research", cfg.meta["model_task"], msgs, ResearchSummary)
            for t in summary.technologies:  # drop evidence paths that do not exist
                if t.evidence_path and t.evidence_path not in snap.tree_sizes:
                    t.evidence_path = None
            steps.append(step("summarize", "research", t2, s2, detail=f"technologies={len(summary.technologies)}"))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"research.summarize: {type(exc).__name__}: {exc}")
            steps.append(step("summarize", "research", t2, s2, "error", exc))
        return {"snapshot": snap, "research": summary, "research_done": True, "steps": steps, "tools": records,
                "errors": errors}

    return research
