class MissingEnvironmentParameter(Exception):
    """Raised when a required environment variable is not found."""


class FolderNotExists(Exception):
    """Raised when trying to access a non-existing folder."""


class LddCommandFailed(Exception):
    """Raised when ldd command fails."""
