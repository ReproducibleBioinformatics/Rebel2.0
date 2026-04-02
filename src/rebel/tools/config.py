import json
from pathlib import Path

from pydantic import AliasGenerator, BaseModel, ConfigDict, Field


class RebelConfig(BaseModel):
    """Configuration schema for Rebel projects.

    Defines the environment requirements including Python versions and system
    dependencies. Supports loading fields using hyphens (e.g., 'python-version')
    via a validation alias generator.

    Attributes:
        python_version: The specific version of Python to use.
        python: A list of Python-specific packages or requirements.
        apt: A list of system-level packages to be installed via apt.
    """

    model_config = ConfigDict(
        alias_generator=AliasGenerator(
            validation_alias=lambda x: x.replace("_", "-"),
        ),
        populate_by_name=True,
    )

    python_version: str | None = Field(default=None)
    python: list[str] = Field(default_factory=list)
    apt: list[str] = Field(default_factory=list)


def load_config(source: str | Path) -> RebelConfig:
    """Load RebelConfig from a JSON file or a JSON string.

    Args:
        source: A path to a JSON file or a raw JSON string.

    Returns:
        An instance of RebelConfig populated with the provided data.

    Raises:
        ValidationError: If the input data does not match the RebelConfig schema.
        json.JSONDecodeError: If the source string is not valid JSON.
    """
    path = Path(source)
    if path.exists() and path.is_file():
        with open(path, "r") as f:
            data = json.load(f)
    else:
        data = json.loads(source)

    return RebelConfig.model_validate(data)
