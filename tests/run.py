"""Runs every test, side by side: python3 tests/run.py"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = ["test_unit", *(f"test_browser.{name}" for name in
        ("TwoStrangers", "LikeStock", "Memory", "Bookmarks", "Setup", "SavedProfile", "ControlPage", "Chooser", "Vpn", "ChangeCountry")),
        "test_agent", "test_script"]
running = {job: subprocess.Popen([sys.executable, "-m", "unittest", job], cwd=HERE, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for job in JOBS}
failed = False
for job, process in running.items():
    output = process.communicate(timeout=300)[0]
    failed |= process.returncode != 0
    print(f"{'ok    ' if process.returncode == 0 else 'FAILED'} {job}")
    if process.returncode:
        print(output)
sys.exit(failed)
