import pytest

from rebel.apt.aptfile import AptFileHandler


@pytest.fixture(scope="module")
def apt_handler():
    """Provides an AptFileHandler instance for testing.

    Uses use_sudo=False because Docker containers typically run as root
    and may not have sudo installed.
    """
    # Initialize once per module to avoid redundantly updating the cache
    return AptFileHandler(use_sudo=False)


def test_get_system_architecture(apt_handler):
    """Test that dpkg successfully returns a system architecture."""
    arch = apt_handler._get_system_architecture()

    assert isinstance(arch, str)
    assert len(arch) > 0
    assert arch in ["amd64", "arm64", "i386", "armhf"]


def test_update_cache(apt_handler):
    """Test that the apt-file cache updates successfully."""
    apt_handler._updated = False

    resp = apt_handler.update_cache(stream=False)

    assert resp.returncode == 0
    assert apt_handler._updated is True


def test_search_library_found(apt_handler):
    """Test searching for a ubiquitous library that should exist in any Debian/Ubuntu base."""
    # libc.so.6 or libssl.so are highly reliable targets for Debian-based systems
    packages = apt_handler.search_library("libc.so.6", filter_arch=True)

    assert isinstance(packages, list)
    assert len(packages) > 0
    assert "libc6" in packages


def test_search_library_not_found(apt_handler):
    """Test that searching for a non-existent file returns an empty list."""
    packages = apt_handler.search_library("nonexistent_fake_library_name_999.so")

    assert isinstance(packages, list)
    assert packages == []


def test_filter_arch_behavior(apt_handler):
    """Test that filtering architectures drops foreign packages."""
    # This test assumes there might be multi-arch packages in the cache.
    # By running with and without the filter, we ensure it doesn't crash
    # and processes the raw output correctly.
    filtered_packages = apt_handler.search_library("libssl.so", filter_arch=True)
    unfiltered_packages = apt_handler.search_library("libssl.so", filter_arch=False)

    assert isinstance(filtered_packages, list)
    assert isinstance(unfiltered_packages, list)
    # The unfiltered list should be at least as large as the filtered list
    assert len(unfiltered_packages) >= len(filtered_packages)
