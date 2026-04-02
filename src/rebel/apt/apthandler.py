import re
from logging import Logger
from pathlib import Path
from typing import List

from ..tools.execute_shell import ShellResponse, run_command
from .aptcache import get_minimal_apt_packages, get_recursive_dependencies
from .exceptions import (
    AptError,
    AptInstallationError,
    AptInvalidPackageError,
)


class AptHandler:
    """Handles system package management using the apt-get utility."""

    _PACKAGE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9\+\-\.]+$")

    def __init__(self, logger: Logger | None = None, use_sudo: bool = True):
        """Initializes the handler. Set use_sudo=False if running as root."""
        self.use_sudo = use_sudo
        self._packages: List[str] = []
        self._prefix = "sudo " if use_sudo else ""
        self.logger = logger
        if self.logger is None:
            self.logger = Logger("rebel")

    def add_package(self, package_name: str) -> None:
        """Validates and adds a package name to the installation queue."""
        package_name = package_name.strip().lower()
        if not self._PACKAGE_PATTERN.fullmatch(package_name):
            raise AptInvalidPackageError(f"Invalid APT package name: '{package_name}'")

        if package_name not in self._packages:
            self._packages.append(package_name)

    def update_index(self) -> ShellResponse:
        """Runs 'apt-get update' to refresh package repositories."""
        self.logger.info("Updating apt cache...")
        command = f"{self._prefix}apt-get update -y"
        resp = run_command(command, stream=True, logger=self.logger)

        if resp.returncode != 0:
            raise AptError(f"Failed to update apt index: {resp.stderr}")
        return resp

    def install_all(self, stream: bool = True) -> ShellResponse:
        """Installs all queued packages using apt-get install."""
        if not self._packages:
            return ShellResponse(
                stdout="No apt packages to install.", stderr="", returncode=0
            )
        self.logger.info("Installing packages:")
        for pkg in self.packages:
            self.logger.info(f"- {pkg}")
        args = " ".join(self._packages)
        command = f"{self._prefix}apt-get install -y {args}"

        resp = run_command(command, stream=stream, logger=self.logger)

        if resp.returncode != 0:
            raise AptInstallationError(
                f"APT installation failed with exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )
        self.logger.info("All packages installed.")
        return resp

    def is_installed(self, package_name: str) -> bool:
        """Checks if a specific package is already installed on the system."""
        command = f"dpkg-query -W -f='${{Status}}' {package_name}"
        resp = run_command(command, logger=self.logger)
        return resp.returncode == 0 and "install ok installed" in resp.stdout

    def save_as_debs(self, output_dir: str | Path) -> ShellResponse:
        """Saves all queued packages and their entire dependency tree as .deb files.

        Args:
            output_dir: Local path where .deb files will be stored.

        Raises:
            AptError: If dependency resolution or downloading fails.
        """
        if not self._packages:
            return ShellResponse(stdout="No packages to save.", stderr="", returncode=0)

        out_path = Path(output_dir).absolute()
        out_path.mkdir(parents=True, exist_ok=True)

        try:
            # Step 1: Remove redundant packages (e.g., if both parent and child are in queue)
            minimal_parents = get_minimal_apt_packages(
                self._packages, logger=self.logger
            )

            # Step 2: Get the absolute full list of every package needed for the tree
            full_tree = get_recursive_dependencies(minimal_parents, logger=self.logger)
            pkg_args = " ".join(full_tree)

            # Step 3: Download debs to the target directory
            command = f"cd {out_path} && {self._prefix}apt-get download {pkg_args}"

            self.logger.info(
                f"Downloading {len(full_tree)} .deb files to {out_path}..."
            )
            resp = run_command(command, stream=True, logger=self.logger)

            if resp.returncode != 0:
                raise AptError(
                    f"Apt-get download failed with exit code {resp.returncode}.\n"
                    f"Output: {resp.stderr or resp.stdout}"
                )

            return resp

        except Exception as e:
            if not isinstance(e, AptError):
                raise AptError(
                    f"An unexpected error occurred during DEB serialization: {str(e)}"
                )
            raise

    @property
    def packages(self) -> List[str]:
        """Returns the list of currently queued packages."""
        return self._packages
