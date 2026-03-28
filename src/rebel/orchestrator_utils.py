import sys
from logging import Logger
from typing import List

from .apt import AptFileHandler, AptHandler
from .python.pyenv import PythonExecutable
from .tools import run_command


def select_best_package(packages: List[str], lib_name: str) -> str:
    """Selects the most suitable library package from a list based on scoring heuristics.

    The function prioritizes runtime libraries over language-specific bindings,
    development headers, documentation, or debug symbols. It uses a scoring system
    to rank packages based on naming conventions common in Linux distributions.

    Args:
        packages: A list of available package names (e.g., ["libssl1.1", "python-ssl"]).
        lib_name: The name of the library file or core name (e.g., "libssl.so.1.1").

    Returns:
        The name of the package with the highest score, or None if the input list
        is empty.
    """
    if not packages:
        return None
    if len(packages) == 1:
        return packages[0]

    scores = {}
    for pkg in packages:
        score = 100
        lang_prefixes = (
            "python-",
            "python3-",
            "r-cran-",
            "r-bioc-",
            "ruby-",
            "perl-",
            "golang-",
            "node-",
            "php-",
        )
        lang_suffixes = ("-perl", "-ruby", "-java", "-elpa")

        if pkg.startswith(lang_prefixes):
            score -= 80

        if pkg.endswith(lang_suffixes):
            score -= 80

        # 2. HIGH PENALTY: Metadata and non-runtime files
        # -dev is tricky: you need it for headers, but NOT for running a pre-compiled binary.
        # Assuming you want the RUNTIME library here.
        if any(
            s in pkg
            for s in ["-dev", "-dbg", "-dbgsym", "-doc", "-static", "-common", "-data"]
        ):
            score -= 20

        core_lib_name = lib_name.split(".so")[0]  # 'libssl' from 'libssl.so.1.1'
        if pkg.startswith(core_lib_name):
            score += 30

        # 5. EXACT NAME MATCH
        # If the package is named EXACTLY 'libfoo1', it's almost certainly the right one.
        if pkg == core_lib_name or (pkg.startswith("lib") and core_lib_name in pkg):
            score += 20

        scores[pkg] = score
    return max(scores, key=scores.get)


def resolve_missing_libraries(
    missing_libs: List[str], logger: Logger, use_sudo: bool = False
) -> List[str]:
    """Find Debian packages providing specific shared libraries using apt-file.

    Args:
        missing_libs: A list of missing .so library filenames to resolve.
        logger: Logger used to print debug infos.
        use_sudo: Whether to use sudo privileges for apt-file operations.

    Returns:
        A sorted list of unique Debian package names that provide the libraries.

    Raises:
        SystemExit: If the apt-file cache update fails.
    """
    if not missing_libs:
        return []

    logger.info("Updating apt-file cache...")
    apt_file = AptFileHandler(use_sudo=use_sudo)
    res = apt_file.update_cache()
    if res.returncode != 0:
        logger.error(f"Failed to update apt-file cache: {res.stderr}")
        sys.exit(1)

    resolved_packages = set()
    for lib in missing_libs:
        logger.info(f"Searching for package providing: {lib}")
        found_pkgs = apt_file.search_library(lib, filter_arch=True)
        if found_pkgs:
            the_pkg = select_best_package(found_pkgs, lib)
            resolved_packages.add(the_pkg)
            logger.info(f" -> Found {the_pkg}")
        else:
            logger.warning(f" -> WARNING: Could not resolve package for {lib}")

    return sorted(list(resolved_packages))


def verify_installations(
    requested_apt: List[str],
    requested_pip: List[str],
    venv_python: PythonExecutable | None,
    logger: Logger,
    use_sudo: bool = False,
) -> bool:
    """Verify that all requested APT and PIP packages are correctly installed.

    Args:
        requested_apt: List of APT package names expected to be installed.
        requested_pip: List of PIP package names expected to be installed.
        venv_python: PythonExecutable for the target venv, or None if skipping PIP.
        logger: Logger used to print debug infos.
        use_sudo: Whether to use sudo privileges for APT checks.

    Returns:
        True if all packages are verified, False if any are missing.
    """
    all_passed = True
    logger.info("\n--- Verifying Installations ---")
    apt_handler = AptHandler(use_sudo=use_sudo)

    # 1. Verify APT Packages
    for pkg in requested_apt:
        if apt_handler.is_installed(pkg):
            logger.info(f"[OK] APT: {pkg}")
        else:
            logger.error(f"[FAIL] APT: {pkg} is missing!")
            all_passed = False

    # 2. Verify PIP Packages
    # Since PipHandler doesn't have an explicit 'is_installed',
    # we use the pip binary directly.

    if len(requested_pip) == 0 or venv_python is None:
        return all_passed

    for pkg in requested_pip:
        # Note: run_command would need to be imported or defined in this scope
        res = run_command(f"{venv_python.pip} show {pkg}")
        if res.returncode == 0:
            logger.info(f"[OK] PIP: {pkg}")
        else:
            logger.error(f"[FAIL] PIP: {pkg} is missing!")
            all_passed = False

    return all_passed
