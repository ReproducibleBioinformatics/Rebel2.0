import logging
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class ShellResponse:
    """A data container for the results of a shell command execution."""

    stdout: str
    stderr: str
    returncode: int


def execute_shell(
    command: str,
    input_data: Optional[str] = None,
    timeout: Optional[float] = None,
    logger: Optional[logging.Logger] = None,
    log_level: int = logging.DEBUG,
) -> ShellResponse:
    """Executes a shell command using communicate(), blocking until completion."""
    if logger:
        logger.debug(f"Executing standard shell command: {command}")

    process = subprocess.Popen(
        command,
        shell=True,
        stdin=subprocess.PIPE if input_data is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        stdout, stderr = process.communicate(input=input_data, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        if logger:
            logger.error(f"Command timed out: {command}")
        raise subprocess.TimeoutExpired(
            process.args, timeout, output=stdout, stderr=stderr
        )

    stdout_str = (stdout or "").strip()
    stderr_str = (stderr or "").strip()

    # Log the final output block if a logger was provided
    if logger:
        if stdout_str:
            logger.log(log_level, stdout_str)
        if stderr_str:
            logger.error(stderr_str)

    return ShellResponse(
        stdout=stdout_str,
        stderr=stderr_str,
        returncode=process.returncode,
    )


def execute_shell_streaming(
    command: str,
    timeout: Optional[float] = None,
    logger: Optional[logging.Logger] = None,
    log_level: int = logging.INFO,
) -> ShellResponse:
    """Executes a shell command and streams output in real-time using threads."""
    if logger:
        logger.debug(f"Executing streaming shell command: {command}")

    process = subprocess.Popen(
        command,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    stdout_captured: List[str] = []
    stderr_captured: List[str] = []

    def stream_reader(pipe, log_list, target_stream, logger_obj, level):
        """Reads lines from a pipe, logs them, and mirrors them to the stream."""
        for line in iter(pipe.readline, ""):
            if line:
                log_list.append(line)
                if logger_obj:
                    # Strip trailing newline because logger adds its own
                    logger_obj.log(level, line.rstrip("\n"))
                else:
                    target_stream.write(line)
                    target_stream.flush()
        pipe.close()

    stdout_thread = threading.Thread(
        target=stream_reader,
        args=(process.stdout, stdout_captured, sys.stdout, logger, log_level),
    )
    # Force stderr to map to logging.ERROR
    stderr_thread = threading.Thread(
        target=stream_reader,
        args=(process.stderr, stderr_captured, sys.stderr, logger, logging.ERROR),
    )

    stdout_thread.start()
    stderr_thread.start()

    try:
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout_thread.join()
        stderr_thread.join()
        if logger:
            logger.error(f"Streaming command timed out: {command}")
        raise subprocess.TimeoutExpired(
            process.args,
            timeout,
            output="".join(stdout_captured),
            stderr="".join(stderr_captured),
        )

    stdout_thread.join()
    stderr_thread.join()

    return ShellResponse(
        stdout="".join(stdout_captured).strip(),
        stderr="".join(stderr_captured).strip(),
        returncode=returncode,
    )


def run_command(
    command: str,
    input_data: Optional[str] = None,
    stream: bool = False,
    timeout: Optional[float] = None,
    logger: Optional[logging.Logger] = None,
    log_level: int = logging.DEBUG,
) -> ShellResponse:
    """Dispatcher function that decides the safest execution strategy."""
    if input_data is not None:
        if stream:
            msg = "Warning: Real-time streaming is disabled when `input_data` is provided. Falling back to standard execution."
            if logger:
                logger.warning(msg)
            else:
                print(msg, file=sys.stderr)

        return execute_shell(
            command,
            input_data=input_data,
            timeout=timeout,
            logger=logger,
            log_level=log_level,
        )

    if stream:
        return execute_shell_streaming(
            command, timeout=timeout, logger=logger, log_level=log_level
        )

    return execute_shell(command, timeout=timeout, logger=logger, log_level=log_level)
