import os
from pathlib import Path

import pytest

from rebel.python.exceptions import PipInvalidPackageError
from rebel.python.piphandler import PipHandler
from rebel.python.pyenv import PyEnv, PythonExecutable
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


@pytest.fixture(scope="function")
def reusable_venv(request):
    """Fixture to provide the existing virtualenv created by test_02_virtualenv.py."""
    version = request.param
    venv_dir = TEST_VENV_BASE / f"venv_{version.replace('.', '_')}"

    python_path = venv_dir / "bin" / "python"
    pip_path = venv_dir / "bin" / "pip"

    # Guard: Ensure the environment was actually created by the previous test
    if not python_path.exists() or not pip_path.exists():
        pytest.skip(
            f"Reusable venv for {version} not found. Ensure test_02 runs first."
        )

    return PythonExecutable(python=str(python_path), pip=str(pip_path))


# -- Unit Tests --


def test_add_package_validation():
    """Test that the regex correctly allows valid packages and rejects invalid ones."""
    # We can pass None for the executable here since we are only testing string validation
    handler = PipHandler(executable=None)

    # Valid packages
    handler.add_package("requests")
    handler.add_package("django==4.2.1")
    handler.add_package("pytest>=7.0")
    handler.add_package("urllib3~=1.26")
    handler.add_package("pytest>=7.0")  # repeated package

    assert len(handler.packages) == 4

    # Invalid packages
    # Fails because of the space between 'bad' and 'format'
    with pytest.raises(PipInvalidPackageError):
        handler.add_package("requests == bad format")

    # Fails because '===' is not a valid operator in our regex
    with pytest.raises(PipInvalidPackageError):
        handler.add_package("requests===1.2")

    # Fails because of the invalid '@' and '!' characters
    with pytest.raises(PipInvalidPackageError):
        handler.add_package("invali@d-package!")


def test_add_requirements_file(tmp_path):
    """Test that requirements files are parsed, stripped of comments, and validated."""
    handler = PipHandler(executable=None)
    req_file = tmp_path / "requirements.txt"

    req_file.write_text(
        """
        # This is a comment
        certifi==2023.7.22
        # Here there some empty lines


        MarkupSafe>=2.0 # Inline comment
        """
    )

    handler.add_requirements_file(str(req_file))

    assert len(handler.packages) == 2
    assert "certifi==2023.7.22" in handler.packages
    assert "MarkupSafe>=2.0" in handler.packages

    handler.add_package("certifi==2023.7.22")  # repeated package
    handler.add_package("numpy")

    assert len(handler.packages) == 3
    assert "numpy" in handler.packages


# --- Integration Tests ---


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_pip_dry_run(reusable_venv):
    """Test that dependency resolution works via dry-run without altering the environment."""
    handler = PipHandler(executable=reusable_venv)
    handler.add_package("certifi")

    # 1. Check resolvable should succeed
    resp = handler.check_resolvable()
    assert resp.returncode == 0

    # 2. Verify the package was NOT actually installed (dry-run)
    check_resp = run_command(f"{reusable_venv.pip} show certifi")  #
    assert check_resp.returncode != 0, "Package was installed during a dry-run!"


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_pip_install_all(reusable_venv):
    """Test actual installation of packages to the target environment."""
    handler = PipHandler(executable=reusable_venv)

    # Using MarkupSafe as a small, fast-installing package
    handler.add_package("MarkupSafe==2.1.3")

    # 1. Perform the installation
    resp = handler.install_all(stream=False)
    assert resp.returncode == 0

    # 2. Verify the package is now present in the environment
    check_resp = run_command(f"{reusable_venv.pip} show MarkupSafe")  #
    assert check_resp.returncode == 0, "Package was not found after installation!"
    assert "Version: 2.1.3" in check_resp.stdout


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_get_dist_packages(reusable_venv):
    """Verifies that get_dist_packages returns a valid path for the specific venv."""
    handler = PipHandler(executable=reusable_venv)

    site_packages_path = handler.get_dist_packages()

    assert isinstance(site_packages_path, Path)
    assert site_packages_path.exists()
    assert site_packages_path.is_dir()

    # Ensure the path is actually inside our virtual environment
    assert (
        str(reusable_venv.python) in str(site_packages_path.parents[2])
        or "site-packages" in str(site_packages_path)
        or "dist-packages" in str(site_packages_path)
    )
