import re
from typing import List

from ..tools.execute_shell import ShellResponse, run_command
from .exceptions import (
    AptError,
    AptInstallationError,
    AptInvalidPackageError,
)


class AptHandler:
    """Handles system package management using the apt-get utility."""

    _PACKAGE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9\+\-\.]+$")

    def __init__(self, use_sudo: bool = True):
        """Initializes the handler. Set use_sudo=False if running as root."""
        self.use_sudo = use_sudo
        self._packages: List[str] = []
        self._prefix = "sudo " if use_sudo else ""

    def add_package(self, package_name: str) -> None:
        """Validates and adds a package name to the installation queue."""
        package_name = package_name.strip().lower()
        if not self._PACKAGE_PATTERN.fullmatch(package_name):
            raise AptInvalidPackageError(f"Invalid APT package name: '{package_name}'")

        if package_name not in self._packages:
            self._packages.append(package_name)

    def update_index(self) -> ShellResponse:
        """Runs 'apt-get update' to refresh package repositories."""
        command = f"{self._prefix}apt-get update -y"
        resp = run_command(command, stream=True)

        if resp.returncode != 0:
            raise AptError(f"Failed to update apt index: {resp.stderr}")
        return resp

    def install_all(self, stream: bool = True) -> ShellResponse:
        """Installs all queued packages using apt-get install."""
        if not self._packages:
            return ShellResponse(
                stdout="No apt packages to install.", stderr="", returncode=0
            )
        args = " ".join(self._packages)
        command = f"{self._prefix}apt-get install -y {args}"

        resp = run_command(command, stream=stream)

        if resp.returncode != 0:
            raise AptInstallationError(
                f"APT installation failed with exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )
        return resp

    def is_installed(self, package_name: str) -> bool:
        """Checks if a specific package is already installed on the system."""
        command = f"dpkg-query -W -f='${{Status}}' {package_name}"
        resp = run_command(command)
        return resp.returncode == 0 and "install ok installed" in resp.stdout

    @property
    def packages(self) -> List[str]:
        """Returns the list of currently queued packages."""
        return self._packages
