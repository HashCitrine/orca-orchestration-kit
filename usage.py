"""Compatibility import for the installable usage module."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "skills" / "orca-team"))
from scripts import usage as implementation

sys.modules[__name__] = implementation
