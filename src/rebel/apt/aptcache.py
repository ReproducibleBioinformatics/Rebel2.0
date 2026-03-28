import re
from logging import Logger
from typing import List

from ..tools.execute_shell import run_command
from .exceptions import AptError


def get_minimal_apt_packages(package_list: List[str], logger: Logger) -> List[str]:
    """Returns minimal apt dependency tree.

    Evaluates a list of apt packages and returns the minimal required set
    by removing any packages that are dependencies of others in the list.
    """
    minimal_packages = set(package_list)
    logger.info(f"Analyzing {len(minimal_packages)} packages...")

    for pkg in package_list:
        if pkg not in minimal_packages:
            continue
        cmd = (
            f"apt-cache depends --recurse --no-recommends --no-suggests "
            f"--no-conflicts --no-breaks --no-replaces --no-enhances {pkg}"
        )
        response = run_command(cmd, logger=logger)

        if response.returncode != 0:
            logger.warning(
                f"Warning: Failed to fetch dependencies for '{pkg}'. "
                f"Stderr: {response.stderr}",
            )
            continue

        for other_pkg in list(minimal_packages):
            if other_pkg == pkg:
                continue
            pattern = re.compile(
                r"(?:^|[\s:<])" + re.escape(other_pkg) + r"(?:[\s>]|$)", re.MULTILINE
            )

            if pattern.search(response.stdout):
                logger.info(
                    f"[-] '{other_pkg}' is a dependency of '{pkg}'. Removing..."
                )
                minimal_packages.remove(other_pkg)

    minimal_packages = sorted(list(minimal_packages))
    logger.info("Found minimal apt packages:")
    for pkg in minimal_packages:
        logger.info(f"- {pkg}")

    return sorted(list(minimal_packages))


def get_recursive_dependencies(
    package_names: list[str], logger: Logger, include_self: bool = True
) -> set[str]:
    """Queries apt-cache to find the full recursive dependency tree.

    Raises:
        AptError: If apt-cache fails to execute or package names are invalid.
    """
    if not package_names:
        return set()

    pkgs_arg = " ".join(package_names)

    # --recurse: follow the tree
    # --no-...: ignore suggested/recommended/conflicting packages
    cmd = (
        f"apt-cache depends --recurse --no-recommends --no-suggests "
        f"--no-conflicts --no-breaks --no-replaces --no-enhances {pkgs_arg}"
    )

    resp = run_command(cmd, logger=logger)

    if resp.returncode != 0:
        raise AptError(
            f"Failed to resolve dependencies for packages: {pkgs_arg}. "
            f"Apt-cache returned: {resp.stderr or resp.stdout}"
        )

    dependencies = {
        line.strip()
        for line in resp.stdout.splitlines()
        if line.strip() and not any(c in line for c in (":", "<", ">", "|", "["))
    }

    if include_self:
        dependencies.update(package_names)
    else:
        dependencies.difference_update(package_names)

    return dependencies
