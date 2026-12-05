"""Single-command entry point that works from any directory or IDE Run button."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure repository root is importable when invoked as `python src/main.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest  # noqa: E402
from src.cli import main as cli_main  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """Run automated tests first (when invoked with no args) then run the CLI pipeline."""
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("Step 1/2: Running automated unit, edge-case, and invariant test suite...")
        exit_code = pytest.main(["-q", str(REPO_ROOT / "tests")])
        if exit_code != 0:
            return int(exit_code)
        print("\nStep 2/2: Running end-to-end valuation, elasticity, and benchmark pipeline...")
        return cli_main(["run"])
    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
