import re
from pathlib import Path

from .exceptions import FolderNotExists, LddCommandFailed
from .execute_shell import run_command


def find_compiled_binaries(path: str | Path) -> list[Path]:
    """Recursively finds compiled binary files in a given directory.

    Searches for files with a '.so' extension (including versioned suffixes
    like .so.1) or a '.o' extension within the specified directory tree.

    Args:
        path: The directory path to search for compiled binaries.

    Returns:
        A list of absolute Path objects pointing to the discovered
        compiled binaries.

    Raises:
        FolderNotExists: If the provided path does not exist or is not
            a directory.
    """
    path = Path(path)
    compiled_binaries = []
    if not path.is_dir():
        raise FolderNotExists(f"{str(path)} is not a folder.")

    so_pattern = re.compile(r"\.so(\.\d+)*$")

    for root, _, files in path.walk():
        for filename in files:
            file_path = (root / filename).resolve()
            if not file_path.is_file():
                continue
            file_path_str = str(file_path)
            if so_pattern.search(file_path_str) or file_path_str.endswith(".o"):
                compiled_binaries.append(file_path)
    return compiled_binaries


def check_binaries_for_missing_deps(path: str | Path):
    """Checks compiled binaries in a path for missing shared library dependencies.

    Uses the 'ldd' command-line tool on each discovered binary to identify
    links to shared libraries that are marked as 'not found'.

    Args:
        path: The directory path containing the binaries to inspect.

    Returns:
        A sorted list of unique error messages or library names that
        were reported as missing by ldd.

    Raises:
        LddCommandFailed: If the ldd command execution fails for any
            of the binaries.
    """
    binaries = find_compiled_binaries(path)
    results = []
    for binary in binaries:
        cmd = f"ldd {str(binary)}"
        resp = run_command(cmd)
        if resp.returncode != 0:
            raise LddCommandFailed(f"Command '{cmd}' failed with error: {resp.stderr}")
        missing = [
            line.strip()
            for line in resp.stdout.splitlines()
            if "not found" in line.lower()
        ]
        if missing:
            results.extend(missing)
    return sorted(results)
