class AptError(Exception):
    """Base exception for all APT-related errors."""


class AptFileError(AptError):
    """Raised when an apt-file operation (search or update) fails."""


class AptInvalidPackageError(AptError):
    """Exception raised when a package name does not match the required Debian format."""


class AptInstallationError(AptError):
    """Exception raised when an 'apt-get install' command fails."""
