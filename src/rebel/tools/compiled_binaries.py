import re
from pathlib import Path

from .exceptions import FolderNotExists, LddCommandFailed
from .execute_shell import run_command

# Regex to detect auditwheel mangled names: e.g., liblzma-61b1002e.so.5
MANGLED_LIB_PATTERN = re.compile(r"-[0-9a-f]{8}\.so")


def find_compiled_binaries(path: str | Path) -> list[Path]:
    """Recursively finds compiled binary files in a given directory."""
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
    """Checks compiled binaries for missing shared library dependencies.

    Iterates through binaries at a given path using `ldd`. It filters out
    internally mangled libraries (common in Python wheels) that `ldd` may
    falsely report as missing because they are loaded at runtime via RPATH.

    Args:
        path: The directory path or file path to scan for compiled binaries.

    Returns:
        A set of unique missing library names (e.g., {"libssl.so.1.1"}).

    Raises:
        LddCommandFailed: If the `ldd` command returns a non-zero exit code.
    """
    binaries = find_compiled_binaries(path)
    results = set()  # Use a set to avoid duplicates automatically

    for binary in binaries:
        cmd = f"ldd {str(binary)}"
        resp = run_command(cmd)

        if resp.returncode != 0:
            raise LddCommandFailed(f"Command '{cmd}' failed with error: {resp.stderr}")

        for line in resp.stdout.splitlines():
            if "not found" in line.lower():
                # Extract the library name (the part before '=>')
                parts = line.split("=>")
                lib_name = parts[0].strip()

                # Check if this is a mangled internal wheel library
                # If it is mangled, it's bundled in the wheel and ldd just can't see it.
                if MANGLED_LIB_PATTERN.search(lib_name):
                    continue

                results.add(lib_name)

    return sorted(list(results))
