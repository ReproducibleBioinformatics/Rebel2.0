from logging import Logger

import pytest

from rebel.apt.aptcache import get_minimal_apt_packages, get_recursive_dependencies
from rebel.apt.exceptions import AptError


def test_overlapping_dependencies_are_removed(capsys):
    """Integration: Tests if known dependencies are successfully removed."""
    test_list = ["build-essential", "dpkg-dev", "libc6-dev", "curl"]
    result = get_minimal_apt_packages(test_list, logger=Logger("rebel"))

    capsys.readouterr()

    # 'dpkg-dev' and 'libc6-dev' should be stripped out
    assert "build-essential" in result
    assert "curl" in result
    assert "dpkg-dev" not in result
    assert "libc6-dev" not in result
    assert len(result) == 2


def test_independent_packages_are_kept(capsys):
    """Integration: Tests that unrelated packages are left alone."""
    test_list = ["curl", "git"]

    result = get_minimal_apt_packages(test_list, logger=Logger("rebel"))
    capsys.readouterr()

    assert result == sorted(test_list)


def test_invalid_package_handling(capsys):
    """Integration: Tests that the subprocess wrapper catches apt-cache errors."""
    fake_package = "this-package-is-fake-12345"
    test_list = ["curl", fake_package]

    # This shouldn't raise an exception, just fail internally and keep both
    result = get_minimal_apt_packages(test_list, logger=Logger("rebel"))
    capsys.readouterr()

    assert "curl" in result
    assert fake_package in result


def test_duplicates_are_removed(capsys):
    """Integration: Tests that exact string duplicates are handled."""
    test_list = ["curl", "curl", "curl"]

    result = get_minimal_apt_packages(test_list, logger=Logger("rebel"))
    capsys.readouterr()

    assert result == ["curl"]


def test_recursive_dependencies_contains_leaf_nodes():
    """Integration: Verify that 'curl' returns its core dependencies."""
    # curl usually depends on libc6 and libcurl4 (or similar)
    targets = ["curl"]
    result = get_recursive_dependencies(targets, logger=Logger("rebel"))

    assert "curl" in result
    # Every debian-based system has libc6; curl will always depend on it
    assert "libc6" in result
    # Should contain more than just the target
    assert len(result) > 1


def test_recursive_dependencies_multiple_targets():
    """Integration: Verify that dependencies from multiple packages are merged."""
    targets = ["curl", "git"]
    result = get_recursive_dependencies(targets, logger=Logger("rebel"))

    assert "curl" in result
    assert "git" in result
    # git depends on git-man; check if recursion found it
    assert "git-man" in result


def test_include_self_flag_functionality():
    """Integration: Verify the include_self toggle works as expected."""
    targets = ["python3"]

    # Case 1: Include self
    with_self = get_recursive_dependencies(
        targets, logger=Logger("rebel"), include_self=True
    )
    assert "python3" in with_self

    # Case 2: Exclude self
    without_self = get_recursive_dependencies(
        targets, logger=Logger("rebel"), include_self=False
    )
    assert "python3" not in without_self
    assert len(without_self) > 0  # Should still have the dependencies


def test_recursive_dependencies_invalid_package_raises_error():
    """Integration: Verify that a non-existent package raises AptError."""
    fake_package = ["non-existent-package-xyz-999"]

    with pytest.raises(AptError) as excinfo:
        get_recursive_dependencies(fake_package, logger=Logger("rebel"))

    assert "Failed to resolve dependencies" in str(excinfo.value)


def test_recursive_dependencies_strips_metadata_symbols():
    """Integration: Verify that output does not contain apt-cache formatting symbols."""
    targets = ["vim"]
    result = get_recursive_dependencies(targets, logger=Logger("rebel"))

    # apt-cache output often contains '|', '<', '>', or ':'
    # Our helper should have stripped these out to leave only raw package names
    for pkg in result:
        assert ":" not in pkg
        assert "|" not in pkg
        assert "<" not in pkg
        assert ">" not in pkg
        assert "[" not in pkg


def test_empty_list_returns_empty_set():
    """Integration: Verify handling of empty input."""
    result = get_recursive_dependencies([], logger=Logger("rebel"))
    assert result == set()
