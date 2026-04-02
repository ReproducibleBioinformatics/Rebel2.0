from logging import Logger
from pathlib import Path

from ..tools.execute_shell import run_command
from ..tools.utils import is_executable_file
from .exceptions import PipUpgradeError, VirtualEnvCreationFailed
from .pyenv import PythonExecutable


def create_virtualenv(
    exec: PythonExecutable, path: str | Path, logger: Logger
) -> PythonExecutable:
    """Creates a new Python virtual environment using the specified executable.

    This function uses the standard library 'venv' module to initialize a
    virtual environment at the given path, upgrades the local pip version,
    and validates that the resulting binaries are functional.

    Args:
        exec: A PythonExecutable instance containing the base python path.
        path: The directory string where the virtual environment will be created.
        logger: logger used to print infos.

    Returns:
        PythonExecutable: A container with paths to the new venv's python and pip.

    Raises:
        VirtualEnvCreationFailed: If the venv command returns a non-zero exit code
            or if the python binary is not found after creation.
        PipUpgradeError: If the initial pip upgrade command fails.
    """
    logger.info(f"Creating Virtualenv using {exec.python}")
    venv_path = Path(path).resolve()

    create_resp = run_command(f"{exec.python} -m venv {venv_path}", logger=logger)

    if create_resp.returncode != 0:
        raise VirtualEnvCreationFailed(
            f"Failed to create virtualenv. Exit code: {create_resp.returncode}. "
            f"Error: {create_resp.stderr}"
        )

    new_python = str(venv_path / "bin" / "python3")
    new_pip = str(venv_path / "bin" / "pip")

    if not is_executable_file(new_python):
        raise VirtualEnvCreationFailed(
            f"Venv reported success, but {new_python} is missing or not executable."
        )

    if not is_executable_file(new_pip):
        raise VirtualEnvCreationFailed(
            f"Venv reported success, but {new_pip} is missing or not executable."
        )

    new_exec = PythonExecutable(python=new_python, pip=new_pip)

    logger.info("Upgrading pip for the new environment...")
    pip_resp = run_command(f"{new_exec.pip} install --upgrade pip", logger=logger)

    if pip_resp.returncode != 0:
        raise PipUpgradeError(
            f"Pip upgrade failed. Exit code: {pip_resp.returncode}. "
            f"Error: {pip_resp.stderr}"
        )

    return new_exec
