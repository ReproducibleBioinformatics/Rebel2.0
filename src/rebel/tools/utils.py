import os
from pathlib import Path

from .exceptions import MissingEnvironmentParameter

# Internal sentinel object to distinguish between a None default and an unset value.
_UNSET = object()


def get_env_parameter(key: str, default: str | None = _UNSET) -> str | None:
    """Retrieves an environment variable or raises an error if it is missing.

    This function attempts to fetch a value from the OS environment. It uses a
    unique sentinel object to differentiate between a user providing `None` as
    a valid default and the parameter being completely omitted.

    If no default is provided and the key does not exist in the environment,
    a custom exception is raised to prevent the application from proceeding
    with undefined configuration.

    Args:
        key: The name of the environment variable to retrieve.
        default: The fallback value if the key is not found. Defaults to a
            private sentinel object that triggers an exception.

    Returns:
        The value of the environment variable if found, or the default value.

    Raises:
        MissingEnvironmentParameter: If the key is not found in the
            environment and no default value was provided.
    """
    value = os.environ.get(key, default=default)
    if value is _UNSET:
        raise MissingEnvironmentParameter(
            f"Missing Environment Parameter with key '{key}'."
        )
    return value


def is_executable_file(path_input: str | Path) -> bool:
    """Checks if a path exists, is a file, and is executable."""
    path = Path(path_input)
    return path.is_file() and os.access(path, os.X_OK)
