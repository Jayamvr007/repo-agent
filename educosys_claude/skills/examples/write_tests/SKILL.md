---
name: write_tests
description: Generate pytest unit tests for Python modules in this project.
when_to_use: When the user asks for tests, pytest, or test coverage for Python code.
---

# Write tests skill

When loaded, follow these steps:

1. Read the target module with `read_file` before writing tests.
2. Use pytest style (`test_*` functions, plain `assert`).
3. Cover happy path, edge cases, and expected errors (e.g. `pytest.raises`).
4. Place tests in `test_<module>.py` next to the module or in a `tests/` folder if the project already uses one.
5. Run `pytest` via `run_command` after writing tests when the user wants verification.

Match naming and imports used elsewhere in the workspace.
