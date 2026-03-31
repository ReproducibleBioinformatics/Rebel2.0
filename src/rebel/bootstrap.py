import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .tools import RebelLogger, run_command

logger = RebelLogger.bootstrap


def _build_and_save_image(bundle_path, image_name, version, custom_dockerfile=None):
    bundle_file = Path(bundle_path).resolve()

    # 1. Resolve the Dockerfile path (favor the custom argument if provided)
    if custom_dockerfile:
        dockerfile_path = Path(custom_dockerfile).resolve()
    else:
        project_root = Path(__file__).parent.parent.parent
        dockerfile_path = (
            project_root / "src" / "rebel" / "docker" / "Dockerfile.bootstrap"
        )

    if not dockerfile_path.exists():
        logger.error(f"Error: Dockerfile not found at {dockerfile_path}")
        sys.exit(1)

    full_tag = f"{image_name}:{version}"
    output_filename = f"{image_name}_{version}.tar.gz"

    if not bundle_file.exists():
        logger.error(f"Error: Bundle not found at {bundle_file}")
        sys.exit(1)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)

        # 2. Isolate from external creds by creating a dummy config
        docker_conf_dir = tmp_path / ".docker_config"
        docker_conf_dir.mkdir()

        # Update current process environment to force local build and BuildKit
        # (These will be inherited by the subprocess)
        os.environ["DOCKER_CONFIG"] = str(docker_conf_dir)
        os.environ["DOCKER_BUILDKIT"] = "1"

        shutil.copy2(bundle_file, tmp_path / bundle_file.name)
        shutil.copy2(dockerfile_path, tmp_path / "Dockerfile.bootstrap")

        logger.info(f"Building {full_tag} using Docker CLI (BuildKit enabled)...")

        # 3. Use the custom run_command function
        build_cmd_str = (
            f'cd "{tmp_path}" && '
            f"docker build -t {full_tag} -f Dockerfile.bootstrap "
            f"--build-arg BUNDLE_PATH=./{bundle_file.name} ."
        )

        response = run_command(build_cmd_str, stream=True)

        if response.returncode != 0:
            logger.error(f"Docker build failed with exit code {response.returncode}")
            sys.exit(1)

        # 4. Execute Docker Save
        logger.info(f"Saving image to {output_filename}...")
        target_path = Path.cwd() / output_filename

        save_cmd_str = f'docker save -o "{target_path}" {full_tag}'

        save_response = run_command(save_cmd_str, stream=True)

        if save_response.returncode != 0:
            logger.error(
                f"Docker save failed with exit code {save_response.returncode}"
            )
            sys.exit(1)

        logger.info(f"Successfully saved image to: {target_path}")


def main():
    """Main Bootstrap entrance function."""
    parser = argparse.ArgumentParser(description="Rebel Bootstrap Image Builder")
    parser.add_argument("--bundle", required=True, help="Path to the .tar.gz bundle")
    parser.add_argument(
        "--image-name", default="rebel-service", help="Name for the docker image"
    )
    parser.add_argument("--version", default="latest", help="Version tag for the image")
    parser.add_argument(
        "--dockerfile", help="Path to a custom Dockerfile.bootstrap", default=None
    )

    args = parser.parse_args()
    _build_and_save_image(args.bundle, args.image_name, args.version, args.dockerfile)


if __name__ == "__main__":
    main()
