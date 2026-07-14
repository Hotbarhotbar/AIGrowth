"""Shared test fixtures and sys.path setup for content-ops-system tests."""

import sys
from pathlib import Path

# Ensure the project root (1content-ops-system/) is on sys.path
# so that "from backend.xxx import ..." works in tests.
_project_root = Path(__file__).resolve().parents[1]
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))
