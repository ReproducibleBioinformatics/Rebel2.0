import os
import re
from logging import Logger
from pathlib import Path

from ..tools.execute_shell import ShellResponse, run_command
from .exceptions import (
    PipDryRunError,
    PipError,
    PipInstallationError,
    PipInvalidPackageError,
)
from .pyenv import PythonExecutable


class PipHandler:
    """Handles package management using a specific Python executable environment."""

    _PACKAGE_PATTERN = re.compile(
        r"^[a-zA-Z0-9_\-\.]+(?:\s*(?:==|>=|<=|>|<|~=|!=)\s*[a-zA-Z0-9_\-\.\*]+)?$"
    )

    def __init__(self, executable: PythonExecutable, logger: Logger | None = None):
        """Initializes the handler with the target Python executable environment."""
        self.logger = logger
        if self.logger is None:
            self.logger = Logger("rebel")
        self.executable = executable
        self._packages: list[str] = []

    def add_package(self, package_str: str) -> None:
        """Validates and adds a single package string to the queue."""
        package_str = package_str.strip()
        if not self._PACKAGE_PATTERN.fullmatch(package_str):
            raise PipInvalidPackageError(f"Invalid package format: '{package_str}'")

        # Prevent duplicate entries in the install command
        if package_str not in self._packages:
            self._packages.append(package_str)

    def add_requirements_file(self, file_path: str) -> None:
        """Reads a requirements file, validates, and adds each package to the queue."""
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"Requirements file not found: {file_path}")

        with open(file_path, "r", encoding="utf-8") as file:
            lines = file.readlines()
        lines = [line.strip() for line in lines]
        lines = [line for line in lines if len(line) > 0 and not line.startswith("#")]
        lines = [line.split(" #")[0] for line in lines]
        for package_req in lines:
            self.add_package(package_req)

    def check_resolvable(self) -> ShellResponse:
        """Performs a dry-run to check if dependencies can be resolved. Raises PipDryRunError if the resolution fails."""
        if not self._packages:
            return ShellResponse(
                stdout="No packages to check.", stderr="", returncode=0
            )
        self.logger.info("Performing pip dry run.")

        args = " ".join(self._packages)
        command = f"{self.executable.pip} install --dry-run {args}"

        resp = run_command(command, logger=self.logger)

        if resp.returncode != 0:
            raise PipDryRunError(
                f"Dependency resolution failed with exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )
        self.logger.info("Dry Run Successfull.")
        return resp

    def install_all(self, stream: bool = True) -> ShellResponse:
        """Installs all queued packages. Raises PipInstallationError if the installation fails."""
        if not self._packages:
            return ShellResponse(
                stdout="No packages to install.", stderr="", returncode=0
            )
        self.logger.info("Installing all pip packages...")

        args = " ".join(self._packages)
        command = f"{self.executable.pip} install {args}"

        resp = run_command(command, stream=stream, logger=self.logger)  #

        if resp.returncode != 0:  #
            raise PipInstallationError(
                f"Installation failed with exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )
        self.logger.info("All python packages installed.")
        return resp

    def get_dist_packages(self) -> Path:
        """Retrieves the absolute path to the 'site-packages' directory of the target environment.

        This method queries the target Python executable using the `sysconfig` module
        to identify where third-party packages are installed (the 'platlib' path).
        This is useful for verifying installation locations or manually inspecting
        installed distributions.

        Returns:
            str: The absolute path to the environment's site-packages directory.

        Raises:
            PipError: If the command fails to execute or the Python environment
                      is unresponsive.
        """
        resp = run_command(
            f"{self.executable.python} -c \"import sysconfig; print(sysconfig.get_path('platlib'))\"",
            logger=self.logger,
        )

        if resp.returncode != 0:
            raise PipError(
                f"Failed to determine the site-packages directory for the target environment.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )

        site_packages_dir = resp.stdout.strip()
        return Path(site_packages_dir)

    def save_as_wheels(self, output_dir: str | Path) -> ShellResponse:
        """Downloads and builds wheel archives for all queued packages and their dependencies.

        Args:
            output_dir: The directory where the .whl files will be saved.

        Returns:
            ShellResponse: The result of the pip wheel command.

        Raises:
            PipError: If the wheel creation process fails.
        """
        if not self._packages:
            return ShellResponse(
                stdout="No packages to save as wheels.", stderr="", returncode=0
            )

        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        package_args = " ".join(self._packages)
        command = f"{self.executable.pip} wheel --wheel-dir={out_path} {package_args}"

        resp = run_command(command, logger=self.logger)

        if resp.returncode != 0:
            raise PipError(
                f"Failed to create wheels in {output_dir}. Exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )

        return resp

    @property
    def packages(self) -> list[str]:
        """Returns the list of currently queued packages."""
        return self._packages
