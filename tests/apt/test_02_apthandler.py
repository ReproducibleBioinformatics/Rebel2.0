import subprocess

import pytest

from rebel.apt.apthandler import AptHandler
from rebel.apt.exceptions import AptError, AptInstallationError, AptInvalidPackageError


@pytest.fixture(scope="function")
def handler():
    """Provides an AptHandler and ensures the 'hello' package is cleaned up."""
    h = AptHandler(use_sudo=False)
    yield h
    subprocess.run(["apt-get", "remove", "-y", "hello"], capture_output=True)


def test_update_index_real(handler):
    """Verifies that apt-get update executes successfully in the container."""
    result = handler.update_index()
    assert result.returncode == 0
    assert "Reading package lists" in result.stdout


def test_full_install_cycle_real(handler):
    """Tests adding, installing, and verifying a real package."""
    pkg = "hello"

    # Pre-condition: Package should not be installed
    subprocess.run(["apt-get", "remove", "-y", pkg], capture_output=True)
    assert handler.is_installed(pkg) is False

    # Action: Add and Install
    handler.add_package(pkg)
    install_result = handler.install_all(stream=True)

    # Post-condition: Success
    assert install_result.returncode == 0
    assert handler.is_installed(pkg) is True


def test_install_invalid_package_real(handler):
    """Verifies that attempting to install a fake package raises the correct error."""
    handler.add_package("this-package-does-not-exist-12345")

    with pytest.raises(AptInstallationError):
        handler.install_all()


def test_is_installed_standard_package(handler):
    """Verifies is_installed logic against a package guaranteed to exist in Docker."""
    # 'bash' or 'coreutils' are present in almost all base images
    assert handler.is_installed("bash") is True


def test_add_package_validation_logic(handler):
    """Verifies regex validation for package names without hitting the shell."""
    with pytest.raises(AptInvalidPackageError):
        handler.add_package("Invalid_Name_With_Caps")

    handler.add_package("valid-package-123")
    assert "valid-package-123" in handler.packages


def test_save_as_debs_creates_directory_and_downloads(handler, tmp_path):
    """Integration: Verifies that debs are downloaded to a new directory."""
    # We use a small, common package to keep the test fast
    pkg = "hello"
    handler.add_package(pkg)

    output_dir = tmp_path / "test_debs"
    result = handler.save_as_debs(output_dir)

    assert result.returncode == 0
    assert output_dir.exists()

    deb_files = list(output_dir.glob("*.deb"))
    assert len(deb_files) > 0
    assert any(pkg in f.name for f in deb_files)


def test_save_as_debs_with_dependencies(handler, tmp_path):
    """Integration: Verifies that dependencies are also downloaded."""
    # 'curl' has clear dependencies like 'libc6' and 'libcurl4'
    handler.add_package("curl")
    output_dir = tmp_path / "curl_deps"

    handler.save_as_debs(output_dir)

    deb_names = [f.name for f in output_dir.glob("*.deb")]

    # The folder should contain more than just curl.deb
    assert len(deb_names) > 1
    # Check for a fundamental dependency (usually libc6)
    assert any("libc6" in name for name in deb_names)


def test_save_as_debs_empty_queue(handler, tmp_path):
    """Integration: Verifies behavior when no packages are queued."""
    output_dir = tmp_path / "empty_dir"

    result = handler.save_as_debs(output_dir)

    assert "No packages to save" in result.stdout
    assert result.returncode == 0
    assert not output_dir.exists()


def test_save_as_debs_invalid_package_raises_error(handler, tmp_path):
    """Integration: Verifies that a non-existent package triggers an AptError."""
    handler.add_package("this-package-is-fake-999")
    output_dir = tmp_path / "error_dir"

    with pytest.raises(AptError) as excinfo:
        handler.save_as_debs(output_dir)

    # The error should come from the dependency resolution or download step
    assert "Failed to resolve" in str(excinfo.value) or "download failed" in str(
        excinfo.value
    )


def test_save_as_debs_handles_existing_directory(handler, tmp_path):
    """Integration: Verifies that it works even if the directory already exists."""
    handler.add_package("hello")
    output_dir = tmp_path / "existing_dir"
    output_dir.mkdir()

    # Create a dummy file to ensure it's not wiped (unless that's intended behavior)
    dummy_file = output_dir / "keep_me.txt"
    dummy_file.write_text("test")

    result = handler.save_as_debs(output_dir)

    assert result.returncode == 0
    assert (output_dir / "keep_me.txt").exists()
    assert len(list(output_dir.glob("*.deb"))) > 0
