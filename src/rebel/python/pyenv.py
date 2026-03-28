import os
import re
from dataclasses import dataclass
from logging import Logger

from dotenv import load_dotenv

from ..tools.execute_shell import run_command
from ..tools.utils import get_env_parameter, is_executable_file
from .exceptions import (
    PyEnvError,
    PyEnvNotFound,
    PythonInstallationError,
    VersionNotFoundError,
)

load_dotenv()


@dataclass
class PythonExecutable:
    """Container for Python and Pip binary absolute paths.

    Attributes:
        python: Absolute path to the python executable.
        pip: Absolute path to the pip executable.
    """

    python: str
    pip: str


class PyEnv:
    """A wrapper for managing Python versions via the pyenv CLI.

    This class provides methods to list available Python versions, locate
    the pyenv root, and install specific versions while validating the
    integrity of the resulting binaries.

    Attributes:
        _VERSION_PATTERN: Regex used to filter valid CPython version strings.
        _LTS_PYTHON_VERSION: Default version used if no version is specified.
    """

    _VERSION_PATTERN = r"3\.(\d\d?)\.(\d\d?)t?"
    _LTS_PYTHON_VERSION = get_env_parameter("LTS_PYTHON_VERSION")

    def __init__(self, logger: Logger | None = None):
        """Initializes the PyEnv wrapper and validates the environment.

        Raises:
            PyEnvNotFound: If pyenv is not installed or the root is unreachable.
            VersionNotFoundError: If the configured LTS version is not available
                in the pyenv registry.
        """
        self.logger = logger or Logger("rebel")
        self._validate_pyenv_installation()
        self._get_available_versions()

        # Ensure the default LTS is actually a valid option
        if PyEnv._LTS_PYTHON_VERSION not in self._available_versions:
            raise VersionNotFoundError(
                f"Configured LTS version {PyEnv._LTS_PYTHON_VERSION} is not installable."
            )

    def _validate_pyenv_installation(self):
        """Checks if pyenv is present and retrieves the root path.

        Raises:
            PyEnvNotFound: If the 'pyenv --version' or 'pyenv root' commands fail.
        """
        resp = run_command("pyenv --version", logger=self.logger)
        if resp.returncode != 0:
            raise PyEnvNotFound("Pyenv executable not found in PATH.")

        root_resp = run_command("pyenv root", logger=self.logger)
        if root_resp.returncode != 0:
            raise PyEnvNotFound("Could not determine pyenv root.")
        self._pyenv_root = root_resp.stdout.strip()

    def _is_good_version(self, version: str):
        if not re.fullmatch(PyEnv._VERSION_PATTERN, version):
            return False
        subversion = int(re.match(PyEnv._VERSION_PATTERN, version).group(1))
        if subversion != 7:
            return subversion > 7
        subsubversion = int(re.match(PyEnv._VERSION_PATTERN, version).group(2))
        return subsubversion > 2

    def _get_available_versions(self):
        """Fetches and filters installable Python versions from pyenv.

        This method populates the interna                                                                                                                                                                                                                                                                                                                                                                                                                                   l `_available_versions` list by
        parsing the output of 'pyenv install --list'.

        Raises:
            PyEnvError: If the pyenv command fails to execute.
        """
        resp = run_command("pyenv install --list", logger=self.logger)
        if resp.returncode != 0:
            raise PyEnvError("Failed to fetch available python versions from pyenv.")

        raw_versions = [x.strip() for x in resp.stdout.splitlines()]
        self._available_versions = [x for x in raw_versions if self._is_good_version(x)]

    def _get_executables(self, version: str) -> PythonExecutable:
        """Helper to construct paths for python and pip binaries.

        Args:
            version: The Python version string (e.g., '3.11.0').

        Returns:
            A PythonExecutable object containing the expected binary paths.
        """
        base_path = os.path.join(self.pyenv_root, "versions", version, "bin")

        # Assuming Unix-like structure
        return PythonExecutable(
            python=os.path.join(base_path, "python"),
            pip=os.path.join(base_path, "pip"),
        )

    def install_python(self, version: str | None = None) -> PythonExecutable:
        """Installs a specific Python version.

        If the version is already installed and verified, the installation
        is skipped.

        Args:
            version: The version string to install. If None, uses the
                configured LTS version.

        Returns:
            The verified PythonExecutable paths for the installed version.

        Raises:
            VersionNotFoundError: If the version isn't in pyenv's list.
            PythonInstallationError: If installation fails or binaries are
                missing/invalid after the process completes.
        """
        version = version or PyEnv._LTS_PYTHON_VERSION

        if version not in self.available_versions:
            raise VersionNotFoundError(
                f"Version {version} is not a valid pyenv version."
            )

        execs = self._get_executables(version)

        # 1. Skip if already installed
        if is_executable_file(execs.python) and is_executable_file(execs.pip):
            self.logger.debug(f"Python {version} already installed at {execs.python}")
            return execs

        # 2. Attempt installation
        self.logger.info(f"Installing Python {version}...")
        resp = run_command(
            f"pyenv install {version} --verbose", stream=True, logger=self.logger
        )

        # 3. Guard: Check return code
        if resp.returncode != 0:
            raise PythonInstallationError(
                f"pyenv install failed with exit code {resp.returncode}. "
                f"Output: {resp.stderr}"
            )

        # 4. Guard: Verify post-installation state
        if not is_executable_file(execs.python):
            raise PythonInstallationError(
                f"Installation reported success, but {execs.python} is not executable."
            )
        if not is_executable_file(execs.pip):
            raise PythonInstallationError(
                f"Installation reported success, but {execs.pip} is not executable."
            )

        self.logger.info(f"Successfully installed Python {version}")
        return execs

    @property
    def available_versions(self) -> list[str]:
        """The list of installable Python versions found by pyenv."""
        return self._available_versions

    @property
    def pyenv_root(self) -> str:
        """The absolute path to the pyenv root directory."""
        return self._pyenv_root
