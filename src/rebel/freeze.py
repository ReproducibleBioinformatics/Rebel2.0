import shutil
import sys
from logging import Logger
from pathlib import Path

from dotenv import load_dotenv

from .apt import AptHandler, get_minimal_apt_packages
from .orchestrator_utils import resolve_missing_libraries, verify_installations
from .python import PipHandler, PyEnv, create_virtualenv
from .tools import (
    RebelConfig,
    RebelLogger,
    check_binaries_for_missing_deps,
    get_env_parameter,
    load_config,
)

load_dotenv()

LTS_PYTHON_VERSION = get_env_parameter("LTS_PYTHON_VERSION")

APP_FOLDER = Path(get_env_parameter("APP_FOLDER"))
CONFIG_PATH = Path(get_env_parameter("CONFIG_PATH"))
OUTPUT_FOLDER = APP_FOLDER / "output"
BUNDLE_FOLDER = Path(get_env_parameter("BUNDLE_FOLDER"))


def install_python(config: RebelConfig, base_path: Path, logger: Logger):
    """Sets up Python, a virtualenv, installs packages, and finds missing C deps."""
    if config.python_version is None:
        config.python_version = LTS_PYTHON_VERSION
    logger.info("Setting Up Python Dependencies...")

    # 1. install required python version
    pyenv = PyEnv(logger=logger)
    tmp_exec = pyenv.install_python(config.python_version)

    if len(config.python) == 0:
        return [], tmp_exec

    # 2. create a virtual environment
    python_exec = create_virtualenv(tmp_exec, base_path / "venv", logger=logger)

    # 3. Perform a dry run to check that the packages are installable
    pip_handler = PipHandler(python_exec)
    for pkg in config.python:
        pip_handler.add_package(pkg)
    logger.info("Checking packages:")
    for pkg in pip_handler.packages:
        logger.info(f"- {pkg}")

    pip_handler.check_resolvable()

    # 4. Installs all pip packages
    pip_handler.install_all()

    # 5. find all compiled C-binaries installed in the virtualenv
    #   and use them to find which C libraries are missing
    missing_c_libraries = check_binaries_for_missing_deps(
        pip_handler.get_dist_packages()
    )
    missing_c_libraries = sorted(list(missing_c_libraries))

    logger.info("Found Missing C Libraries:")
    for clib in missing_c_libraries:
        logger.info(f"- {clib}")

    return {
        "missing_c_libraries": missing_c_libraries,
        "exec": python_exec,
        "handler": pip_handler,
        "pyenv_root": pyenv.pyenv_root,
    }


def install_apt(config: RebelConfig, logger: Logger):
    """Minimizes, updates, and installs requested system APT packages."""
    if len(config.apt) == 0:
        return AptHandler(use_sudo=False)
    logger.info("Setting Up APT Packages...")

    # 1. Get the minimal APT Package List
    config.apt = get_minimal_apt_packages(config.apt, logger=logger)

    # 2. Ensure Apt index is updated
    apt_handler = AptHandler(use_sudo=False, logger=logger)
    apt_handler.update_index()

    # 3. Install Apt Packages
    for pkg in config.apt:
        apt_handler.add_package(pkg)
    apt_handler.install_all(stream=True)
    return apt_handler


def main():
    """Loads config and orchestrates the full Python and APT installation flow with verbose logging."""
    RebelLogger.standard.info("Initializing Environment")
    for folder in [APP_FOLDER, OUTPUT_FOLDER, BUNDLE_FOLDER]:
        if not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            RebelLogger.standard.info(f"Created directory: {folder}")
        else:
            RebelLogger.standard.info(f"Directory already exists: {folder}")

    if not CONFIG_PATH.is_file():
        RebelLogger.standard.error(f"Configuration file not found at {CONFIG_PATH}")
        raise SystemExit(1)

    RebelLogger.standard.info(f"Loading Configuration from {CONFIG_PATH}")
    config = load_config(CONFIG_PATH)

    python_metadata = {}
    if (config.python_version is not None) or (len(config.python) > 0):
        RebelLogger.python.info(
            f"Setting up Python Environment (Version: {config.python_version or 'LTS'})"
        )
        python_metadata = install_python(config, APP_FOLDER, logger=RebelLogger.python)

        missing_libs = python_metadata.get("missing_c_libraries", [])
        if missing_libs:
            RebelLogger.standard.info(
                f"Found {len(missing_libs)} missing C libraries. Resolving dependencies..."
            )
            for missing_lib in missing_libs:
                RebelLogger.standard.info(f"    - {missing_lib}")
            resolved_apt = resolve_missing_libraries(
                missing_libs, logger=RebelLogger.apt
            )
            config.apt += resolved_apt
            RebelLogger.apt.info(f"Added {len(resolved_apt)} packages to APT queue.")
            for pkg in resolved_apt:
                RebelLogger.apt.info(f"    - {pkg}")
    else:
        RebelLogger.standard.info(
            "No Python configuration detected. Skipping Python setup."
        )

    RebelLogger.standard.info("Executing APT Installation Pipeline")
    RebelLogger.standard.info(f"Queueing {len(config.apt)} system packages...")
    apt_handler = install_apt(config, logger=RebelLogger.apt)
    RebelLogger.apt.info("APT packages processed.")

    RebelLogger.standard.info("Verifying Installations")
    all_passed = verify_installations(
        config.apt,
        config.python,
        python_metadata.get("exec"),
        logger=RebelLogger.standard,
    )

    if not all_passed:
        RebelLogger.standard.error(
            "\nCRITICAL FAILURE: Not all packages were installed correctly. !!!"
        )
        sys.exit(1)
    RebelLogger.standard.info("All sanity checks passed.")

    RebelLogger.standard.info("Packaging and Bundling")
    deb_path = OUTPUT_FOLDER / "debs"
    wheels_path = OUTPUT_FOLDER / "wheels"
    pyenv_path = OUTPUT_FOLDER / "pyenv"

    RebelLogger.apt.info("Saving APT packages as .deb files...")
    apt_handler.save_as_debs(deb_path)

    pip_handler = python_metadata.get("handler")
    if pip_handler is not None:
        RebelLogger.python.info("Exporting Python wheels...")
        pip_handler.save_as_wheels(wheels_path)

        RebelLogger.python.info("Archiving PyEnv root...")
        shutil.copytree(python_metadata["pyenv_root"], pyenv_path, dirs_exist_ok=True)

    RebelLogger.standard.info("Creating final compressed bundle...")
    bundle_name = BUNDLE_FOLDER / "bundle"
    shutil.make_archive(str(bundle_name), "gztar", OUTPUT_FOLDER)

    RebelLogger.standard.info("Pipeline completed successfully!")
    RebelLogger.standard.info(f"Bundle location: {bundle_name}.tar.gz")


if __name__ == "__main__":
    main()
