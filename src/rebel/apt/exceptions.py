class AptError(Exception):
    """Base exception for all APT-related errors."""


class AptFileError(AptError):
    """Raised when an apt-file operation (search or update) fails."""
