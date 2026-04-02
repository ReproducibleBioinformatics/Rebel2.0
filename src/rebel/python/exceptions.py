class PyEnvError(Exception):
    """Base exception for PyEnv wrapper errors."""


class PyEnvNotFound(PyEnvError):
    """Raised when pyenv is not installed on the system."""


class PythonInstallationError(PyEnvError):
    """Raised when a Python installation fails or the resulting binaries are invalid."""


class VersionNotFoundError(PyEnvError):
    """Raised when the requested Python version is not available for installation."""


class VirtualEnvError(Exception):
    """Base exception for virtualenv operations."""


class VirtualEnvCreationFailed(VirtualEnvError):
    """Raised when the venv module fails to create an environment."""


class PipUpgradeError(VirtualEnvError):
    """Raised when pip fails to upgrade within the new environment."""


class PipError(Exception):
    """Base exception for PipHandler errors."""


class PipInvalidPackageError(PipError):
    """Raised when a package string is improperly formatted."""


class PipDryRunError(PipError):
    """Raised when pip cannot resolve the requested dependencies."""


class PipInstallationError(PipError):
    """Raised when pip fails to install the requested packages."""
