"""The tools step on the wizard page: its script runs in Node with a small DOM (``wizard_page.cjs``) and scripted answers."""
import shutil
import subprocess
from pathlib import Path

import pytest

DRIVER = Path(__file__).with_name("wizard_page.cjs")
PAGE = Path(__file__).resolve().parents[3] / "templates" / "install" / "install.html"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="the page script needs Node.js")


@pytest.mark.parametrize("scenario", [
    "steps", "choices", "present_tools", "install_and_failure", "reloaded_page", "cancel", "skip_everything", "guides",
    "guide_window", "recheck", "polling", "changed_folder", "choices_per_folder", "state_unavailable"])
def test_tools_step_of_the_page(scenario):
    done = subprocess.run([NODE, str(DRIVER), str(PAGE), scenario], capture_output=True, text=True, encoding="utf-8",
                          timeout=30)

    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == f"{scenario} passed"
