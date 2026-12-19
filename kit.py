#!/usr/bin/env python3
"""Repository entry point for the installable Orca Team CLI."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "skills" / "orca-team"))
from scripts import kit as implementation

if __name__ == "__main__":
    sys.exit(implementation.main())

sys.modules[__name__] = implementation
