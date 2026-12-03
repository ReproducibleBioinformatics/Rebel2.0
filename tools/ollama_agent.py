#!/usr/bin/env python3
"""Example discovery agent for `rebel scan --agent`, backed by a local LLM (Ollama).

    rebel scan ... --agent "python3 tools/ollama_agent.py"

Reads REBEL's JSON context on stdin, asks the local model for ONE fix, prints
the suggestion as JSON on stdout. Nothing leaves the machine. The model can
be any Ollama model (REBEL_MODEL, default qwen2.5-coder:7b); OLLAMA_URL
defaults to http://localhost:11434. If REBEL_FILE_INDEX points to an index
from `rebel contents fetch`, files the model names are mapped to the Ubuntu
packages that ship them before answering.

This is a starting point: a real agent can add web search, read the package
sources, keep a memory of earlier fixes, etc. REBEL only needs the protocol.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path

PROMPT = """You fix failed installations of R packages on a fixed platform.
Platform: {distribution}, R {r_version} (from the distribution, it cannot change), {arch}.
Package: {package} {version}
Dependencies already compiled in the build: {deps}
System (apt) packages already installed: {apt}

Earlier suggestions for this package and what happened:
{history}

Last lines of the failed install:
----
{log}
----

Answer with ONE JSON object, nothing else, one of:
{{"action": "apt", "packages": ["<ubuntu package>", ...], "missing_files": ["<file the log says is missing>"], "reason": "..."}}
{{"action": "constraint", "dep": "<dependency name or R>", "op": "<|<=|>=|>", "version": "<version>", "reason": "..."}}
   (use this when THIS version of the package cannot work with the installed version of a dependency or of R,
    so another version of the package must be chosen)
{{"action": "give_up", "reason": "..."}}
Use exact Ubuntu package names for the platform. Do not repeat a suggestion that already failed."""


def ask(prompt: str) -> dict:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/generate"
    body = {"model": os.environ.get("REBEL_MODEL", "qwen2.5-coder:7b"), "prompt": prompt,
            "format": "json", "stream": False, "options": {"temperature": 0}}
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(json.loads(r.read())["response"])


def main() -> None:
    ctx = json.load(sys.stdin)
    p = ctx["platform"]
    history = "\n".join(f"- {json.dumps(h['suggestion'])} -> still failed: ...{h['log'][-400:]}"
                        for h in ctx.get("history", [])) or "(none)"
    answer = ask(PROMPT.format(
        distribution=p["distribution"], r_version=p["r_version"], arch=p["arch"],
        package=ctx["package"], version=ctx["version"],
        deps=", ".join(f"{k} {v}" for k, v in ctx.get("dependencies", {}).items()) or "(none)",
        apt=", ".join(ctx.get("apt_installed", [])) or "(none)",
        history=history, log=ctx["log"][-4000:]))
    index_path = os.environ.get("REBEL_FILE_INDEX")
    if index_path and answer.get("action") == "apt" and answer.get("missing_files"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from rebel.contents import FileIndex

        index = FileIndex.load(Path(index_path))
        found = [pkg for f in answer["missing_files"] for pkg in index.which(f)[:1]]
        if found:  # the index knows which package really ships the file
            answer["packages"] = list(dict.fromkeys(found))
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
