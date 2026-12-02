"""Thin wrapper around the docker CLI.

``DockerConfig`` holds what depends on the machine running REBEL, not on the
recipe: network mode, proxy variables, and an optional replacement for a
base image (e.g. the same Ubuntu image with a corporate CA added). It is
read from ``rebel-docker.json`` when that file exists, so recipes and the
database never contain machine-specific settings.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILE = "rebel-docker.json"


@dataclass
class DockerConfig:
    network: str = ""
    env: dict[str, str] = field(default_factory=dict)  # passed to run and as build args
    mounts: list[str] = field(default_factory=list)  # "host:container:ro", run time only
    base_image_override: dict[str, str] = field(default_factory=dict)
    docker: str = "docker"

    @classmethod
    def load(cls, path: Path | str = CONFIG_FILE) -> "DockerConfig":
        p = Path(path)
        return cls(**json.loads(p.read_text())) if p.exists() else cls()

    def image(self, base_image: str) -> str:
        return self.base_image_override.get(base_image, base_image)

    def run_args(self) -> list[str]:
        args = []
        if self.network:
            args += ["--network", self.network]
        for k, v in self.env.items():
            args += ["-e", f"{k}={v}"]
        for m in self.mounts:
            args += ["-v", m]
        return args


@dataclass
class Result:
    exit_code: int
    output: str
    duration_s: float


def _run(cmd: list[str], script: str | None = None, timeout: float | None = None) -> Result:
    start = time.monotonic()
    proc = subprocess.run(
        cmd, input=script, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout
    )
    return Result(proc.returncode, proc.stdout, time.monotonic() - start)


class Docker:
    def __init__(self, config: DockerConfig | None = None):
        self.config = config or DockerConfig()
        self.bin = self.config.docker

    def run(self, image: str, script: str, arch: str = "amd64", timeout: float | None = None) -> Result:
        cmd = [self.bin, "run", "--rm", "-i", "--platform", f"linux/{arch}", *self.config.run_args(),
               image, "bash", "-s"]
        return _run(cmd, script, timeout)

    def start(self, name: str, image: str, arch: str = "amd64") -> None:
        """Start a long-lived container (kept until ``remove``)."""
        self.remove(name)
        cmd = [self.bin, "run", "-d", "--name", name, "--platform", f"linux/{arch}", *self.config.run_args(),
               image, "sleep", "infinity"]
        res = _run(cmd)
        if res.exit_code != 0:
            raise RuntimeError(f"cannot start container {name}:\n{res.output}")

    def exists(self, name: str) -> bool:
        return _run([self.bin, "inspect", name]).exit_code == 0

    def exec(self, name: str, script: str, timeout: float | None = None) -> Result:
        return _run([self.bin, "exec", "-i", name, "bash", "-s"], script, timeout)

    def remove(self, name: str) -> None:
        _run([self.bin, "rm", "-f", name])

    def commit(self, name: str, tag: str) -> None:
        res = _run([self.bin, "commit", name, tag])
        if res.exit_code != 0:
            raise RuntimeError(res.output)

    def image_exists(self, tag: str) -> bool:
        return _run([self.bin, "image", "inspect", tag]).exit_code == 0

    def build_from_text(self, dockerfile: str, tag: str, timeout: float | None = None) -> Result:
        """Build a context-less image from Dockerfile text (default network, no build args)."""
        return _run([self.bin, "build", "--progress=plain", "-t", tag, "-"], dockerfile, timeout)

    def build(self, context: Path, tag: str, base_image: str, timeout: float | None = None) -> Result:
        """``docker build`` a REBEL context. Proxy variables go in as build args
        (Docker does not persist those in the image)."""
        cmd = [self.bin, "build", "--progress=plain", "-t", tag,
               "--build-arg", f"BASE_IMAGE={self.config.image(base_image)}"]
        if self.config.network:
            cmd += ["--network", self.config.network]
        for k, v in self.config.env.items():
            cmd += ["--build-arg", f"{k}={v}"]
        return _run(cmd + [str(context)], timeout=timeout)
