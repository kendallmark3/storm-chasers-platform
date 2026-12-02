"""LangChain tool interfaces over the read-only GitHub client, plus a repository retriever.

The tools are LangChain StructuredTools so they can be bound to a model for tool calling later;
in this slice the Research Agent calls them directly (deterministic retrieval), and the model
chooses *which* files to read through structured output.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Callable, List

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from app.contracts import RepoFile, RepoRef, RepoSnapshot
from app.github.client import GitHubClient


class RepoSession:
    """Holds the per-execution snapshot and enforces fetch budgets."""

    def __init__(self, client: GitHubClient, max_files: int, max_file_bytes: int, max_total_bytes: int):
        self.client = client
        self.snapshot: RepoSnapshot | None = None
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.bytes_read = 0
        self.on_tool: Callable[[str, bool, str], None] = lambda *_: None

    def budget_left(self) -> bool:
        assert self.snapshot
        return len(self.snapshot.files) < self.max_files and self.bytes_read < self.max_total_bytes

    def load(self, repo: RepoRef, max_tree_entries: int) -> RepoSnapshot:
        self.snapshot = self.client.snapshot(repo, max_tree_entries=max_tree_entries)
        return self.snapshot

    def read(self, path: str) -> RepoFile:
        assert self.snapshot
        if path in self.snapshot.files:
            return self.snapshot.files[path]
        if not self.budget_left():
            raise RuntimeError("file budget exhausted")
        remaining = self.max_total_bytes - self.bytes_read
        f = self.client.read_file(self.snapshot, path, max_bytes=min(self.max_file_bytes, remaining))
        self.bytes_read += len((f.content or "").encode())
        self.snapshot.files[path] = f
        return f


class ReadFileArgs(BaseModel):
    path: str = Field(description="Repository-relative file path from the tree listing.")


class LoadRepoArgs(BaseModel):
    repo_url: str
    ref: str | None = None


def build_github_tools(session: RepoSession, max_tree_entries: int) -> dict[str, StructuredTool]:
    def load_repository(repo_url: str, ref: str | None = None) -> dict:
        from app.github.client import parse_repo_url

        try:
            snap = session.load(parse_repo_url(repo_url, ref), max_tree_entries)
            session.on_tool("github_load_repository", True, f"{snap.repo.full_name}@{snap.commit_sha[:12]}")
        except Exception as exc:
            session.on_tool("github_load_repository", False, f"{type(exc).__name__}: {exc}")
            raise
        return {
            "repository": snap.repo.full_name,
            "commit_sha": snap.commit_sha,
            "visibility": snap.visibility,
            "files": len(snap.tree),
            "languages": snap.languages,
        }

    def read_file(path: str) -> str:
        try:
            f = session.read(path)
            session.on_tool("github_read_file", True, path)
        except Exception as exc:
            session.on_tool("github_read_file", False, f"{path}: {exc}")
            return f"ERROR: could not read {path}: {exc}"
        if f.content is None:
            return f"[{path}: binary or non-text file, {f.size} bytes]"
        numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(f.lines(), 1))
        return numbered + ("\n[truncated]" if f.truncated else "")

    return {
        "github_load_repository": StructuredTool.from_function(
            load_repository,
            name="github_load_repository",
            description="Resolve a GitHub repository URL to a commit SHA and list its files (read-only).",
            args_schema=LoadRepoArgs,
        ),
        "github_read_file": StructuredTool.from_function(
            read_file,
            name="github_read_file",
            description="Read one text file from the loaded repository at the pinned commit, with line numbers.",
            args_schema=ReadFileArgs,
        ),
    }


# ---------------------------------------------------------------- retrieval

CATEGORY_TERMS = {
    "architecture": "service controller module layer api interface config component boundary dependency docker compose",
    "security": "password secret token auth csrf cors session cookie key credential encrypt hash permission admin sql inject",
    "maintainability": "test todo fixme deprecated duplicate refactor lint format type readme docs",
    "production_readiness": "health log metric monitor timeout retry docker deploy ci workflow env prod profile migration backup",
}
_WORD = re.compile(r"[a-z_]{3,}")


def to_documents(snapshot: RepoSnapshot, chunk_lines: int = 80) -> list[Document]:
    docs: list[Document] = []
    for path, f in snapshot.files.items():
        if not f.content:
            continue
        lines = f.lines()
        for start in range(0, max(len(lines), 1), chunk_lines):
            chunk = lines[start : start + chunk_lines]
            body = "\n".join(f"{start + i + 1}: {ln}" for i, ln in enumerate(chunk))
            docs.append(
                Document(
                    page_content=body,
                    metadata={"path": path, "line_start": start + 1, "line_end": start + len(chunk)},
                )
            )
    return docs


class RepoRetriever(BaseRetriever):
    """Keyword-scored retriever over repository chunks; dependency-free and deterministic."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    documents: List[Document]
    k: int = 12
    max_chars: int = 60_000

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> List[Document]:
        terms = Counter(_WORD.findall(query.lower()))
        scored = []
        for idx, doc in enumerate(self.documents):
            words = Counter(_WORD.findall(doc.page_content.lower()))
            score = sum(min(words[t], 5) * w for t, w in terms.items())
            path = doc.metadata["path"].lower()
            score += sum(4 for t in terms if t in path)
            scored.append((score, -idx, doc))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        out, total = [], 0
        for score, _, doc in scored:
            if len(out) >= self.k or total + len(doc.page_content) > self.max_chars:
                continue
            out.append(doc)
            total += len(doc.page_content)
        return out
