"""Discovery agent: reads a failed install log and suggests one fix.

REBEL never interprets build logs itself. When an install fails, the log goes
to an *agent* (any program: a local LLM, a script, a person at a prompt), which
answers with one suggestion. REBEL applies it and installs again; if it still
fails, the new log goes back to the agent together with what was already
tried, until the install passes or the agent gives up or the round limit is
reached. Only a suggestion that made the install pass becomes knowledge in
the database (``decided_by = 'agent'``, with the agent's reason as evidence).

Protocol (``CommandAgent``): REBEL runs the command, writes one JSON object
on its standard input and reads one JSON object from its standard output.

Input::

    {"platform": {"name", "distribution", "r_version", "arch"},
     "package": "sf", "version": "1.0-16",
     "dependencies": {"Rcpp": "1.0.12", ...},       # exact versions in the build
     "apt_installed": ["libgdal-dev", ...],         # system packages already present
     "log": "...last lines of the failed install...",
     "history": [{"suggestion": {...}, "log": "..."}, ...]}

Output, one of::

    {"action": "apt", "packages": ["libudunits2-dev"], "reason": "..."}
    {"action": "constraint", "dep": "R", "op": ">=", "version": "4.4.0", "reason": "..."}
         # this version of the package needs another version of a dependency (or of R),
         # undeclared in its DESCRIPTION: REBEL stores it *on trial* and re-plans; it becomes
         # knowledge only if the version chosen with it installs, otherwise it is deleted
    {"action": "give_up", "reason": "..."}

The agent may use any tool it likes (web search, ``rebel contents which`` to
find the Ubuntu package that ships a file). Everything it proposes is still
only a candidate until an install test passes with it.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field

_APT_NAME = re.compile(r"^[a-z0-9][a-z0-9.+-]+$")
_OPS = {">=", ">", "<=", "<", "=="}


@dataclass
class Suggestion:
    action: str  # apt / constraint / give_up
    reason: str = ""
    packages: list[str] = field(default_factory=list)
    dep: str = ""
    op: str = ""
    version: str = ""

    def to_json(self) -> dict:
        d = {"action": self.action, "reason": self.reason}
        if self.action == "apt":
            d["packages"] = self.packages
        elif self.action == "constraint":
            d.update(dep=self.dep, op=self.op, version=self.version)
        return d

    @classmethod
    def parse(cls, data: dict) -> "Suggestion":
        """Validate an agent answer; anything malformed is a give_up."""
        action = data.get("action")
        reason = str(data.get("reason", ""))[:2000]
        if action == "apt":
            pkgs = [p for p in data.get("packages", []) if isinstance(p, str) and _APT_NAME.match(p)]
            if pkgs:
                return cls("apt", reason, packages=pkgs)
        elif action == "constraint":
            dep, op, version = str(data.get("dep", "")), str(data.get("op", "")), str(data.get("version", ""))
            if dep and op in _OPS and version:
                return cls("constraint", reason, dep=dep, op=op, version=version)
        elif action == "give_up":
            return cls("give_up", reason)
        return cls("give_up", f"unusable answer: {json.dumps(data)[:300]}")


class NoAgent:
    """No discovery: a failure stays a failure (the measure of what works with no help)."""

    name = "none"

    def suggest(self, context: dict) -> Suggestion:
        return Suggestion("give_up", "no agent configured")


class CommandAgent:
    """Any external program speaking the JSON protocol above (e.g. a local LLM agent)."""

    def __init__(self, command: str, timeout: float = 900):
        self.command, self.timeout = command, timeout
        self.name = command

    def suggest(self, context: dict) -> Suggestion:
        try:
            r = subprocess.run(shlex.split(self.command), input=json.dumps(context), capture_output=True,
                               text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return Suggestion("give_up", f"agent did not answer: {e!r}")
        out = r.stdout.strip()
        start, end = out.find("{"), out.rfind("}")
        try:
            return Suggestion.parse(json.loads(out[start:end + 1]))
        except (ValueError, TypeError):
            return Suggestion("give_up", f"agent answer is not JSON (exit {r.returncode}): {out[:300]}")
