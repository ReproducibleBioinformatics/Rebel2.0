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
    command: str, input_data: Optional[str] = None, timeout: Optional[float] = None
) -> ShellResponse:
    """Executes a shell command using communicate(), blocking until completion.

    Best for standard execution, especially when passing data to stdin.
    """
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
        raise subprocess.TimeoutExpired(
            process.args, timeout, output=stdout, stderr=stderr
        )

    return ShellResponse(
        stdout=(stdout or "").strip(),
        stderr=(stderr or "").strip(),
        returncode=process.returncode,
    )


def execute_shell_streaming(
    command: str, timeout: Optional[float] = None
) -> ShellResponse:
    """Executes a shell command and streams output in real-time using threads.

    Best for long-running scripts where you need real-time console feedback.
    """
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

    def stream_reader(pipe, log_list, target_stream):
        """Reads lines from a pipe, logs them, and mirrors them to the stream."""
        for line in iter(pipe.readline, ""):
            if line:
                log_list.append(line)
                target_stream.write(line)
                target_stream.flush()
        pipe.close()

    stdout_thread = threading.Thread(
        target=stream_reader, args=(process.stdout, stdout_captured, sys.stdout)
    )
    stderr_thread = threading.Thread(
        target=stream_reader, args=(process.stderr, stderr_captured, sys.stderr)
    )

    stdout_thread.start()
    stderr_thread.start()

    try:
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout_thread.join()
        stderr_thread.join()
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
) -> ShellResponse:
    """Dispatcher function that decides the safest execution strategy.

    Rules:
    1. If `input_data` is provided, it forces the use of standard `execute_shell`.
    2. If `stream=True` (and no input is provided), it uses `execute_shell_streaming`.
    3. If neither is specific, defaults to standard `execute_shell`.
    """
    # Safety Check: Combining real-time streaming with manual stdin pushing
    # without deadlocking is notoriously difficult in Python. If the user wants
    # to send input, we prioritize input safety over streaming.
    if input_data is not None:
        if stream:
            print(
                "Warning: Real-time streaming is disabled when `input_data` is provided. "
                "Falling back to standard execution.",
                file=sys.stderr,
            )
        return execute_shell(command, input_data=input_data, timeout=timeout)

    # If no input is needed and streaming is requested, use the threaded version.
    if stream:
        return execute_shell_streaming(command, timeout=timeout)

    # Default fallback
    return execute_shell(command, timeout=timeout)
