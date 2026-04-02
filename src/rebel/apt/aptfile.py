from ..tools.execute_shell import ShellResponse, run_command
from .exceptions import AptFileError


class AptFileHandler:
    """Handles searching for packages that provide specific files using apt-file."""

    def __init__(self, use_sudo: bool = True):
        """Initializes the handler. Set use_sudo to True if not running as root."""
        self.use_sudo = use_sudo
        self._system_arch = self._get_system_architecture()
        self._updated = False

    def _get_system_architecture(self) -> str:
        """Dynamically fetches the host system's primary architecture."""
        resp = run_command("dpkg --print-architecture")
        if resp.returncode == 0 and resp.stdout:
            return resp.stdout.strip()
        return "amd64"  # Safe fallback if dpkg fails for some reason

    def update_cache(self, stream: bool = True) -> ShellResponse:
        """Updates the apt-file cache. This is required before searching.

        Usually requires sudo privileges.
        """
        command = "apt-file update"
        if self.use_sudo:
            command = f"sudo {command}"
        resp = run_command(command, stream=stream)

        if resp.returncode != 0:
            raise AptFileError(
                f"Failed to update apt-file cache with exit code {resp.returncode}.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )
        self._updated = True
        return resp

    def search_library(self, library_name: str, filter_arch: bool = True) -> list[str]:
        """Uses apt-file to find which package provides a specific library or file name.

        Args:
            library_name: The file or library name to search for (e.g., 'libssl.so').
            exact_match: If True, uses regex to ensure the library name matches
                         the end of the file path exactly.
            filter_arch: If True, drops packages meant for foreign architectures
                         (e.g., :i386) that do not match the host system.
        """
        if not self._updated:
            self.update_cache()
        command = f"apt-file search {library_name}"

        resp = run_command(command)

        if resp.returncode != 0:
            if resp.returncode == 1 and not resp.stderr:
                return []
            raise AptFileError(
                f"apt-file search failed.\n"
                f"Ensure 'apt-file' is installed and updated.\n"
                f"Output: {resp.stderr or resp.stdout}"
            )

        packages = set()

        # Output format is usually "package-name: /path/to/library.so"
        # Or multi-arch: "package-name:i386: /path/to/library.so"
        for line in resp.stdout.splitlines():
            if ":" not in line:
                continue
            # Split only on the first colon to separate the package name from the path
            raw_pkg = line.split(": ", 1)[0].strip()

            if filter_arch and ":" in raw_pkg:
                base_pkg, pkg_arch = raw_pkg.split(":", 1)
                if pkg_arch == self._system_arch or pkg_arch == "all":
                    packages.add(base_pkg)
                continue
            else:
                packages.add(raw_pkg)

        return list(packages)
