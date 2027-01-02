"""Runs the offline queue for the selected projects (aistation/projqueue.py). Started by the Offline work tab."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from aistation import projqueue  # noqa: E402

if __name__ == "__main__":
    projqueue.main()
