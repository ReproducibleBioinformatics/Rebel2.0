from types import SimpleNamespace

import pytest
from packaging import version

from rebel.python.exceptions import PipInvalidPackageError
from rebel.python.piphandler import PipHandler
from rebel.python.pyenv import PythonExecutable
from rebel.tools.execute_shell import run_command

from .test_01_pyenv import test_versions
from .test_02_virtualenv import TEST_VENV_BASE


@pytest.fixture(scope="function")
def reusable_venv(request):
    """Fixture to provide the existing virtualenv and its original version string."""
    version_str = request.param
    venv_dir = TEST_VENV_BASE / f"venv_{version_str.replace('.', '_')}"

    python_path = venv_dir / "bin" / "python"
    pip_path = venv_dir / "bin" / "pip"

    # Guard: Ensure the environment was actually created by the previous test
    if not python_path.exists() or not pip_path.exists():
        pytest.skip(
            f"Reusable venv for {version_str} not found. Ensure test_02 runs first."
        )

    # Return a container holding the executable object AND the raw version string
    return SimpleNamespace(
        exe=PythonExecutable(python=str(python_path), pip=str(pip_path)),
        version=version_str,
    )


# -- Unit Tests --


def test_add_package_validation():
    """Check if packages are correctly added to the package list."""
    handler = PipHandler(executable=None)
    handler.add_package("requests")
    handler.add_package("django==4.2.1")

    assert len(handler.packages) == 2

    with pytest.raises(PipInvalidPackageError):
        handler.add_package("requests == bad format")


def test_add_requirements_file(tmp_path):
    """Check if packages are correctly added from a requirements.txt file."""
    handler = PipHandler(executable=None)
    req_file = tmp_path / "requirements.txt"
    req_file.write_text("certifi==2023.7.22\nMarkupSafe>=2.0")

    handler.add_requirements_file(str(req_file))
    assert len(handler.packages) == 2


# --- Integration Tests ---


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_pip_dry_run(reusable_venv):
    """Test that dependency resolution works via dry-run."""
    handler = PipHandler(executable=reusable_venv.exe)
    handler.add_package("certifi")

    resp = handler.check_resolvable()
    assert resp.returncode == 0

    # Verify dry-run didn't install anything
    check_resp = run_command(f"{reusable_venv.exe.pip} show certifi")
    assert check_resp.returncode != 0


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_pip_install_all(reusable_venv):
    """Test actual installation using version logic derived from the fixture."""
    handler = PipHandler(executable=reusable_venv.exe)

    clean_version = reusable_venv.version
    if clean_version[-1] == "t":
        clean_version = clean_version[:-1]
    current_py = version.parse(clean_version)

    if current_py < version.parse("3.9.0"):
        numpy_spec = "1.21.6"
    elif current_py < version.parse("3.12.0"):
        numpy_spec = "1.26.4"
    else:
        numpy_spec = "2.4.3"

    handler.add_package(f"numpy=={numpy_spec}")
    handler.add_package("MarkupSafe==2.1.3")

    resp = handler.install_all(stream=False)
    assert resp.returncode == 0

    # Verify installation
    check_resp = run_command(f"{reusable_venv.exe.pip} show MarkupSafe")
    assert "Version: 2.1.3" in check_resp.stdout


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_get_dist_packages(reusable_venv):
    """Verifies site-packages path resolution."""
    handler = PipHandler(executable=reusable_venv.exe)
    site_packages_path = handler.get_dist_packages()

    assert site_packages_path.exists()
    # Check that the path relates to our specific python executable
    assert str(site_packages_path.parents[2]) in str(reusable_venv.exe.python)


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_save_as_wheels_basic(reusable_venv, tmp_path):
    """Integration: Verifies that wheels are downloaded."""
    handler = PipHandler(executable=reusable_venv.exe)
    handler.add_package("MarkupSafe==2.1.3")

    # Use the version string to name the output directory for clarity
    output_dir = tmp_path / f"wheels_{reusable_venv.version}"
    resp = handler.save_as_wheels(output_dir)

    assert resp.returncode == 0

    wheels = list(output_dir.glob("markupsafe-2.1.3-*.whl", case_sensitive=False))
    assert len(wheels) > 0, f"No wheel found in {output_dir}"


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_save_as_wheels_recursive_dependencies(reusable_venv, tmp_path):
    """Check if save_as_wheels saves recursive dependencies."""
    handler = PipHandler(executable=reusable_venv.exe)
    handler.add_package("requests==2.31.0")

    output_dir = tmp_path / "requests_bundle"
    handler.save_as_wheels(output_dir)

    wheel_files = list(output_dir.glob("*.whl"))
    assert any("urllib3" in f.name for f in wheel_files)


@pytest.mark.parametrize("reusable_venv", test_versions, indirect=True)
def test_save_as_wheels_empty_queue(reusable_venv, tmp_path):
    """Verifies behavior when the package queue is empty for a specific version."""
    handler = PipHandler(executable=reusable_venv.exe)

    output_dir = tmp_path / "should_not_exist"
    resp = handler.save_as_wheels(output_dir)

    assert "No packages to save" in resp.stdout
    assert not output_dir.exists()
