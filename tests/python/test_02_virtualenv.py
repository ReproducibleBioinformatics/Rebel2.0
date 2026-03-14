import os
from pathlib import Path

import pytest

from rebel.python.exceptions import VirtualEnvCreationFailed
from rebel.python.pyenv import PyEnv, PythonExecutable
from rebel.python.virtualenv import create_virtualenv
from rebel.tools.execute_shell import run_command
from rebel.tools.utils import get_env_parameter

raw_test_versions = get_env_parameter("PYTHON_TEST_VERSIONS", default="")
test_versions = [v for v in raw_test_versions.split(";") if v] + [
    PyEnv._LTS_PYTHON_VERSION
]
test_versions = sorted(list(set(test_versions)))

TEST_VENV_BASE = Path(
    os.path.abspath(os.path.join(os.path.dirname(__file__), ".test_venvs"))
)


def __get_version_string(version: str):
    """Helper to normalize version string for comparison."""
    if version.endswith("t"):
        version = version[:-1]
    return f"Python {version}"


@pytest.mark.parametrize("version", test_versions)
def test_virtualenv_integration(version):
    """Comprehensive integration test for virtualenv creation.

    For each version, this test verifies:
    1. Successful environment creation.
    2. Absolute path resolution.
    3. Correct Python version reporting using run_command.
    4. Successful pip functionality (pip list).
    5. Environment isolation (sys.prefix).
    """
    pyenv = PyEnv()
    base_exec = pyenv.install_python(version)

    venv_dir = TEST_VENV_BASE / f"venv_{version.replace('.', '_')}"

    venv_execs = create_virtualenv(base_exec, str(venv_dir))

    assert os.path.isabs(venv_execs.python), (
        f"Python path should be absolute: {venv_execs.python}"
    )
    assert os.path.isabs(venv_execs.pip), (
        f"Pip path should be absolute: {venv_execs.pip}"
    )

    version_resp = run_command(f"{venv_execs.python} --version")
    assert version_resp.returncode == 0

    expected_str = __get_version_string(version)
    assert expected_str in version_resp.stdout, (
        f"Expected {expected_str}, got {version_resp.stdout}"
    )

    # Verify Pip Functionality for this specific version
    pip_resp = run_command(f"{venv_execs.pip} list")
    assert pip_resp.returncode == 0
    assert "pip" in pip_resp.stdout.lower()

    # Verify Isolation (sys.prefix should be the venv directory)
    prefix_resp = run_command(f"{venv_execs.python} -c 'import sys; print(sys.prefix)'")
    assert prefix_resp.returncode == 0
    assert prefix_resp.stdout.strip() == str(venv_dir.resolve())


def test_virtualenv_invalid_base_exec(tmp_path):
    """Test that providing a non-existent base python raises an error."""
    fake_exec = PythonExecutable(
        python="/usr/bin/non_existent_python", pip="/usr/bin/pip"
    )
    venv_dir = tmp_path / "failed_venv"

    with pytest.raises(VirtualEnvCreationFailed):
        create_virtualenv(fake_exec, str(venv_dir))
