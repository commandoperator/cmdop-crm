#!/usr/bin/env python3
"""Django entry for this instance: the core's Django tree first, then this instance's own packages."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "core" / "projects" / "solution" / "django")]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings_test")

if __name__ == "__main__":
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
