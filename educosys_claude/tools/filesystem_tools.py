import os
import subprocess

from langchain.tools import tool

from educosys_claude.guardrails.policy import (
    check_path_allowed,
    max_read_bytes,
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
def read_file(file_path: str) -> str:
    """Read and return the contents of a file."""
    err = check_path_allowed(file_path, for_write=False)
    if err:
        return err
    if not os.path.exists(file_path):
        return f"Error: file not found: {file_path}"
    if not os.path.isfile(file_path):
        return f"Error: path is not a file: {file_path}"
    limit = max_read_bytes()
    size = os.path.getsize(file_path)
    if size > limit:
        return f"Error: file too large ({size} bytes). Max allowed is {limit} bytes"
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError:
        return f"Error: file is not valid UTF-8 text: {file_path}"
    except PermissionError:
        return f"Error: permission denied: {file_path}"
    except Exception as e:
        return f"Error: {e}"


@tool
def write_file(file_path: str, content: str) -> str:
    """Write content to a file, creating it and any parent directories if needed."""
    err = check_path_allowed(file_path, for_write=True)
    if err:
        return err
    try:
        if os.path.dirname(file_path):
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Written to {file_path}"
    except PermissionError:
        return f"Error: permission denied: {file_path}"
    except Exception as e:
        return f"Error: {e}"


@tool
def append_file(file_path: str, content: str) -> str:
    """Append content to an existing file."""
    err = check_path_allowed(file_path, for_write=True)
    if err:
        return err
    if not os.path.exists(file_path):
        return f"Error: file not found: {file_path}"
    if not os.path.isfile(file_path):
        return f"Error: path is not a file: {file_path}"
    try:
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(content)
        return f"Appended to {file_path}"
    except PermissionError:
        return f"Error: permission denied: {file_path}"
    except Exception as e:
        return f"Error: {e}"


@tool
def list_directory(directory: str) -> str:
    """List files and subdirectories inside a directory."""
    err = check_path_allowed(directory, for_write=False)
    if err:
        return err
    if not os.path.exists(directory):
        return f"Error: directory not found: {directory}"
    if not os.path.isdir(directory):
        return f"Error: path is not a directory: {directory}"
    try:
        entries = os.listdir(directory)
        return "\n".join(sorted(entries)) if entries else "(empty directory)"
    except PermissionError:
        return f"Error: permission denied: {directory}"
    except Exception as e:
        return f"Error: {e}"


@tool
def file_exists(file_path: str) -> str:
    """Check whether a file or directory exists."""
    err = check_path_allowed(file_path, for_write=False)
    if err:
        return err
    return str(os.path.exists(file_path))
