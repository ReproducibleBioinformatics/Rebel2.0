class PyEnvError(Exception):
    """Base exception for PyEnv wrapper errors."""


class PyEnvNotFound(PyEnvError):
    """Raised when pyenv is not installed on the system."""


class PythonInstallationError(PyEnvError):
    """Raised when a Python installation fails or the resulting binaries are invalid."""


class VersionNotFoundError(PyEnvError):
    """Raised when the requested Python version is not available for installation."""
