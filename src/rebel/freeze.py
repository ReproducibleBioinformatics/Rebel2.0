import argparse
import shutil
import sys
import tempfile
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

LTS_PYTHON_VERSION = get_env_parameter("LTS_PYTHON_VERSION", default="3.12.13")


def install_python(config: RebelConfig, base_path: Path, logger: Logger):
    """Sets up Python, a virtualenv, installs packages, and finds missing C deps."""
    if config.python_version is None:
        config.python_version = LTS_PYTHON_VERSION
    logger.info("Setting Up Python Dependencies...")

    pyenv = PyEnv(logger=logger)
    tmp_exec = pyenv.install_python(config.python_version)

    if len(config.python) == 0:
        return [], tmp_exec

    python_exec = create_virtualenv(tmp_exec, base_path / "venv", logger=logger)

    pip_handler = PipHandler(python_exec)
    for pkg in config.python:
        pip_handler.add_package(pkg)

    logger.info("Checking packages:")
    for pkg in pip_handler.packages:
        logger.info(f"- {pkg}")

    pip_handler.check_resolvable()
    pip_handler.install_all()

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

    config.apt = get_minimal_apt_packages(config.apt, logger=logger)

    apt_handler = AptHandler(use_sudo=False, logger=logger)
    apt_handler.update_index()

    for pkg in config.apt:
        apt_handler.add_package(pkg)
    apt_handler.install_all(stream=True)
    return apt_handler


def main():
    """Loads config and orchestrates the full Python and APT installation flow."""
    parser = argparse.ArgumentParser(description="Rebel Environment Orchestrator")

    parser.add_argument(
        "--config", type=Path, required=True, help="Path to the config file"
    )
    parser.add_argument(
        "--bundle-folder",
        type=Path,
        default=Path("."),
        help="Target folder for the final bundle",
    )

    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as temp_app_dir:
        app_folder = Path(temp_app_dir)

        output_folder = app_folder / "output"
        bundle_folder = args.bundle_folder

        RebelLogger.freeze.info("Initializing Environment")
        for folder in [output_folder, bundle_folder]:
            if not folder.exists():
                folder.mkdir(parents=True, exist_ok=True)
                RebelLogger.freeze.info(f"Created directory: {folder}")

        if not args.config.is_file():
            RebelLogger.freeze.error(f"Configuration file not found at {args.config}")
            raise SystemExit(1)

        RebelLogger.freeze.info(f"Loading Configuration from {args.config}")
        config = load_config(args.config)

        python_metadata = {}
        if (config.python_version is not None) or (len(config.python) > 0):
            RebelLogger.python.info(
                f"Setting up Python Environment (Version: {config.python_version or 'LTS'})"
            )
            python_metadata = install_python(
                config, app_folder, logger=RebelLogger.python
            )

            missing_libs = python_metadata.get("missing_c_libraries", [])
            if missing_libs:
                RebelLogger.freeze.info(
                    f"Found {len(missing_libs)} missing C libraries. Resolving..."
                )
                resolved_apt = resolve_missing_libraries(
                    missing_libs, logger=RebelLogger.apt
                )
                config.apt += resolved_apt
        else:
            RebelLogger.freeze.info(
                "No Python configuration detected. Skipping Python setup."
            )

        RebelLogger.freeze.info("Executing APT Installation Pipeline")
        apt_handler = install_apt(config, logger=RebelLogger.apt)

        RebelLogger.freeze.info("Verifying Installations")
        all_passed = verify_installations(
            config.apt,
            config.python,
            python_metadata.get("exec"),
            logger=RebelLogger.freeze,
        )

        if not all_passed:
            RebelLogger.freeze.error("\nCRITICAL FAILURE: Sanity checks failed.")
            sys.exit(1)

        RebelLogger.freeze.info("Packaging and Bundling")
        deb_path = output_folder / "debs"
        wheels_path = output_folder / "wheels"
        pyenv_path = output_folder / "pyenv"

        apt_handler.save_as_debs(deb_path)

        pip_handler = python_metadata.get("handler")
        if pip_handler is not None:
            pip_handler.save_as_wheels(wheels_path)
            shutil.copytree(
                python_metadata["pyenv_root"], pyenv_path, dirs_exist_ok=True
            )

        RebelLogger.freeze.info("Creating final compressed bundle...")
        bundle_name = bundle_folder / "bundle"
        # We archive the output_folder inside the temp directory
        shutil.make_archive(str(bundle_name), "gztar", output_folder)

        RebelLogger.freeze.info("Pipeline completed successfully!")
        RebelLogger.freeze.info(f"Bundle location: {bundle_name}.tar.gz")


if __name__ == "__main__":
    main()
