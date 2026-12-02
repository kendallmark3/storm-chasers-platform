"""Test doubles: a scripted LangChain chat model and a recorded GitHub HTTP transport.

These replace only the *network edges* (Bedrock, GitHub). Orchestration, LangChain structured output parsing,
tools, retrieval, validation and reporting run for real.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

Responder = Callable[[str, list], dict]


class ScriptedChatModel(BaseChatModel):
    """Answers structured-output requests through real tool-call messages, like Bedrock Converse does."""

    responder: Any
    model_name: str = "scripted"
    usage: tuple[int, int] = (1000, 200)
    fail_with: Optional[str] = None

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        names = [getattr(t, "__name__", None) or t["name"] for t in tools]
        return self.bind(schema_names=names)

    def _generate(self, messages, stop=None, run_manager=None, schema_names=None, **kwargs) -> ChatResult:
        if self.fail_with:
            raise RuntimeError(self.fail_with)
        name = (schema_names or ["Unknown"])[0]
        args = self.responder(name, messages)
        msg = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call_1", "type": "tool_call"}],
                        usage_metadata={"input_tokens": self.usage[0], "output_tokens": self.usage[1],
                                        "total_tokens": sum(self.usage)})
        return ChatResult(generations=[ChatGeneration(message=msg)])


EXCERPT = re.compile(r'<excerpt path="([^"]+)" lines="(\d+)-(\d+)">\n(.*?)\n</excerpt>', re.S)


def default_responder(name: str, messages: list) -> dict:
    """Plausible agent outputs grounded in whatever repository content the prompt carries."""
    human = messages[-1].content
    if name == "WorkflowPlan":
        return {"categories": ["architecture", "security", "maintainability", "production_readiness"],
                "focus": "overall quality", "in_scope": True, "rationale": "general assessment requested"}
    if name == "FileSelection":
        paths = re.findall(r"^(\S+) \(\d+\)$", human, re.M)
        return {"paths": [p for p in paths if p.endswith((".py", ".java", ".ts", ".tsx", ".yml", ".sql"))][:8],
                "reason": "source and config"}
    if name == "ResearchSummary":
        files = re.findall(r'<file path="([^"]+)">', human)
        return {"purpose": "Purpose per README.", "architecture_summary": "Layered application.",
                "technologies": [{"name": "Python", "kind": "language", "evidence_path": files[0] if files else None},
                                 {"name": "Imaginary", "kind": "framework", "evidence_path": "does/not/exist.txt"}],
                "structure_notes": "src and tests.", "documentation_quality": "Basic README.",
                "key_paths": files[:5]}
    if name == "AnalysisResult":
        findings = []
        for path, start, _end, body in EXCERPT.findall(human):
            for raw in body.splitlines():
                no, _, text = raw.partition(": ")
                if len(text.strip()) > 12:
                    findings.append({"category": "architecture", "severity": "medium",
                                     "title": f"Observation in {path}", "description": "Grounded observation.",
                                     "file_path": path, "line_start": int(no), "line_end": int(no),
                                     "evidence_quote": text.strip(), "recommendation": "Review."})
                    break
            if len(findings) >= 3:
                break
        findings.append({"category": "security", "severity": "high", "title": "Fabricated claim",
                         "description": "Quote does not exist.", "file_path": findings[0]["file_path"] if findings else "x",
                         "line_start": 1, "line_end": 1, "evidence_quote": "this text is not in the repository at all",
                         "recommendation": "n/a"})
        return {"findings": findings,
                "checks_to_run": ["missing_ci", "missing_license", "dockerfile_root_user", "missing_tests",
                                  "lockfile_missing", "run_shell_command"],
                "plan_rationale": "confirm structural facts deterministically",
                "maintainability_assessment": "Moderate.",
                "production_readiness": "Not production ready.", "recommended_improvements": ["Add CI"],
                "limitations": ["Static reading only."]}
    raise AssertionError(f"unexpected schema {name}")


class RecordedGitHub(httpx.BaseTransport):
    """Serves the GitHub REST and raw endpoints the client uses from an in-memory file map."""

    def __init__(self, owner: str, name: str, files: dict[str, bytes], sha: str = "a" * 40, private: bool = False,
                 installed: bool = True, description: str = "fixture repo"):
        self.owner, self.name, self.files, self.sha = owner, name, files, sha
        self.private, self.installed, self.description = private, installed, description
        self.requests: list[httpx.Request] = []

    def _json(self, data, status=200):
        return httpx.Response(status, json=data)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url, path = request.url, request.url.path
        authed = request.headers.get("Authorization") == "Bearer ghs_installation_token_xxxxxxxxxxxxxxxxxxxx"
        base = f"/repos/{self.owner}/{self.name}"
        if url.host == "raw.githubusercontent.com":
            prefix = f"/{self.owner}/{self.name}/{self.sha}/"
            if self.private or not path.startswith(prefix):
                return httpx.Response(404)
            p = httpx.URL(path[len(prefix):]).path
            return httpx.Response(200, content=self.files[p]) if p in self.files else httpx.Response(404)
        if path == f"{base}/installation":
            return self._json({"id": 42}) if self.installed else self._json({"message": "Not Found"}, 404)
        if path == "/app/installations/42/access_tokens" and request.method == "POST":
            body = json.loads(request.content)
            assert body["permissions"] == {"contents": "read", "metadata": "read"}
            return self._json({"token": "ghs_installation_token_xxxxxxxxxxxxxxxxxxxx"}, 201)
        if self.private and not authed:
            return self._json({"message": "Not Found"}, 404)
        if path == base:
            return self._json({"private": self.private, "default_branch": "main", "description": self.description})
        if path.startswith(f"{base}/commits/"):
            return self._json({"sha": self.sha})
        if path == f"{base}/git/trees/{self.sha}":
            return self._json({"sha": self.sha, "truncated": False, "tree": [
                {"path": p, "type": "blob", "size": len(b)} for p, b in sorted(self.files.items())]})
        if path == f"{base}/languages":
            return self._json({"Python": 1000})
        if path.startswith(f"{base}/contents/"):
            p = httpx.URL(path[len(f"{base}/contents/"):]).path
            return httpx.Response(200, content=self.files[p]) if p in self.files else httpx.Response(404)
        return self._json({"message": "Not Found"}, 404)


def load_dir(root: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and ".git" not in p.relative_to(root).parts:
            out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out
