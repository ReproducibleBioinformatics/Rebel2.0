import os
import subprocess

import pytest

from rebel.python.pyenv import PyEnv, VersionNotFoundError
from rebel.tools.utils import get_env_parameter

raw_test_versions = get_env_parameter("PYTHON_TEST_VERSIONS", default="")
test_versions = raw_test_versions.split(";")


def __correct_version(version: str, stdout: str):
    if version[-1] == "t":
        version = version[:-1]
    return f"Python {version}" in stdout


def test_pyenv_initialization():
    """Test that PyEnv initializes and finds the pre-installed LTS version."""
    pyenv = PyEnv()

    # Verify it found the correct root
    assert pyenv.pyenv_root == "/root/.pyenv"

    # Verify the LTS version is recognized as available
    assert pyenv._LTS_PYTHON_VERSION in pyenv.available_versions


def test_install_existing_version():
    """Test that installing an already installed version returns valid paths immediately."""
    pyenv = PyEnv()
    lts_version = pyenv._LTS_PYTHON_VERSION

    # This should be practically instantaneous since it's in Dockerfile.base
    execs = pyenv.install_python(lts_version)

    assert os.path.exists(execs.python)
    assert os.path.exists(execs.pip)
    assert os.access(execs.python, os.X_OK)

    # Execute the specific python binary to check its reported version
    result = subprocess.run([execs.python, "--version"], capture_output=True, text=True)

    assert result.returncode == 0
    assert __correct_version(lts_version, result.stdout)


@pytest.mark.parametrize("new_version", test_versions)
def test_install_new_version(new_version):
    """Test that pyenv can successfully download, compile, and execute various new versions."""
    pyenv = PyEnv()

    execs = pyenv.install_python(new_version)

    # Verify both python and pip exist and are executable
    assert os.path.exists(execs.python)
    assert os.access(execs.python, os.X_OK)

    assert os.path.exists(execs.pip)
    assert os.access(execs.pip, os.X_OK)

    # Execute the specific python binary to check its reported version
    result = subprocess.run([execs.python, "--version"], capture_output=True, text=True)

    assert result.returncode == 0
    assert __correct_version(new_version, result.stdout)


def test_invalid_version():
    """Test that an invalid version raises the expected exception."""
    pyenv = PyEnv()
    with pytest.raises(VersionNotFoundError):
        pyenv.install_python("99.99.99")
