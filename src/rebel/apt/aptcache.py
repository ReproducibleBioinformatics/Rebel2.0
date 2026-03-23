import re
import sys
from typing import List

from ..tools.execute_shell import run_command


def get_minimal_apt_packages(package_list: List[str]) -> List[str]:
    """Returns minimal apt dependency tree.

    Evaluates a list of apt packages and returns the minimal required set
    by removing any packages that are dependencies of others in the list.
    """
    minimal_packages = set(package_list)
    print(f"Analyzing {len(minimal_packages)} packages...")

    for pkg in package_list:
        if pkg not in minimal_packages:
            continue
        cmd = (
            f"apt-cache depends --recurse --no-recommends --no-suggests "
            f"--no-conflicts --no-breaks --no-replaces --no-enhances {pkg}"
        )
        response = run_command(cmd)

        if response.returncode != 0:
            print(
                f"Warning: Failed to fetch dependencies for '{pkg}'. "
                f"Stderr: {response.stderr}",
                file=sys.stderr,
            )
            continue

        for other_pkg in list(minimal_packages):
            if other_pkg == pkg:
                continue
            pattern = re.compile(
                r"(?:^|[\s:<])" + re.escape(other_pkg) + r"(?:[\s>]|$)", re.MULTILINE
            )

            if pattern.search(response.stdout):
                print(f"[-] '{other_pkg}' is a dependency of '{pkg}'. Removing...")
                minimal_packages.remove(other_pkg)

    return sorted(list(minimal_packages))
