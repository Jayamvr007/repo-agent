import os
import subprocess

from langchain.tools import tool

from educosys_claude.guardrails.policy import (
    check_path_allowed,
    shell_blocked_substrings,
    shell_timeout_seconds,
)


def _is_blocked(command: str) -> bool:
    blocked = shell_blocked_substrings()
    return any(b in command for b in blocked)


def _format_result(result: subprocess.CompletedProcess) -> str:
    parts = []
    if result.stdout:
        parts.append(result.stdout.rstrip())
    if result.stderr:
        parts.append(f"STDERR: {result.stderr.rstrip()}")
    if result.returncode != 0:
        parts.append(f"Exit code: {result.returncode}")
    return "\n".join(parts) if parts else "(no output)"


@tool
def run_command(command: str) -> str:
    """Run a shell command and return its output. Times out after 30 seconds."""
    timeout = shell_timeout_seconds()
    if not command or not command.strip():
        return "Error: command cannot be empty"
    if _is_blocked(command):
        return "Error: command is not allowed for safety reasons"
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return _format_result(result)
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {timeout} seconds"
    except Exception as e:
        return f"Error: {e}"


@tool
def run_in_directory(command: str, directory: str) -> str:
    """Run a shell command inside a specific directory. Times out after 30 seconds."""
    timeout = shell_timeout_seconds()
    if not command or not command.strip():
        return "Error: command cannot be empty"
    if not directory or not directory.strip():
        return "Error: directory cannot be empty"
    dir_err = check_path_allowed(directory, for_write=False)
    if dir_err:
        return dir_err
    if not os.path.exists(directory):
        return f"Error: directory does not exist: {directory}"
    if not os.path.isdir(directory):
        return f"Error: path is not a directory: {directory}"
    if _is_blocked(command):
        return "Error: command is not allowed for safety reasons"
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            cwd=directory,
            timeout=timeout,
        )
        return _format_result(result)
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {timeout} seconds"
    except Exception as e:
        return f"Error: {e}"
