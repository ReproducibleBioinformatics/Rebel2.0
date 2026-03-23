from rebel.apt.aptcache import get_minimal_apt_packages


def test_overlapping_dependencies_are_removed(capsys):
    """Integration: Tests if known dependencies are successfully removed."""
    test_list = ["build-essential", "dpkg-dev", "libc6-dev", "curl"]
    result = get_minimal_apt_packages(test_list)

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

    result = get_minimal_apt_packages(test_list)
    capsys.readouterr()

    assert result == sorted(test_list)


def test_invalid_package_handling(capsys):
    """Integration: Tests that the subprocess wrapper catches apt-cache errors."""
    fake_package = "this-package-is-fake-12345"
    test_list = ["curl", fake_package]

    # This shouldn't raise an exception, just fail internally and keep both
    result = get_minimal_apt_packages(test_list)
    capsys.readouterr()

    assert "curl" in result
    assert fake_package in result


def test_duplicates_are_removed(capsys):
    """Integration: Tests that exact string duplicates are handled."""
    test_list = ["curl", "curl", "curl"]

    result = get_minimal_apt_packages(test_list)
    capsys.readouterr()

    assert result == ["curl"]
