import pytest

from rebel.python.piphandler import PipHandler
from rebel.python.pyenv import PythonExecutable
from rebel.tools.compiled_binaries import (
    check_binaries_for_missing_deps,
    find_compiled_binaries,
)

from .test_02_virtualenv import TEST_VENV_BASE
from .test_03_piphandler import test_versions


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


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_find_binaries_in_venv(reusable_venv):
    """Verify that find_compiled_binaries identifies .so files in the venv."""
    handler = PipHandler(executable=reusable_venv)
    site_packages = handler.get_dist_packages()  #
    binaries = find_compiled_binaries(site_packages)  #

    assert isinstance(binaries, list)
    assert any(b.suffix == ".so" or ".so." in b.name for b in binaries)


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_check_missing_deps(reusable_venv):
    """Ensure ldd check runs without failing on venv binaries."""
    handler = PipHandler(executable=reusable_venv)
    site_packages = handler.get_dist_packages()
    missing = check_binaries_for_missing_deps(site_packages)
    assert isinstance(missing, list)
