import subprocess

import pytest

from rebel.apt.apthandler import AptHandler
from rebel.apt.exceptions import AptInstallationError, AptInvalidPackageError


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
