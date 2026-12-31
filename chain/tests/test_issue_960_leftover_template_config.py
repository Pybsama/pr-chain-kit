"""#960: the workflow configuration check must pass when an earlier job on the same Mac left its copy behind."""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[2]
STEP_NAME = "Verify workflow configuration matches the kit"


def test_config_check_runs_twice_in_one_temporary_folder():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    step = re.search(rf"(?ms)^      - name: {re.escape(STEP_NAME)}\n(.*?)(?=^      - name: |\Z)", workflow)
    assert step, "ci.yml has no configuration check step"
    run = re.search(r"(?m)^        run: \|\n((?:^          .*\n?)+)", step.group(1))
    assert run, "the configuration check step has no run script"
    script = textwrap.dedent(run.group(1))

    with tempfile.TemporaryDirectory(prefix="issue-960-") as raw:
        # The step calls `python`, which a machine may have only as python3.
        bin_dir = pathlib.Path(raw) / "bin"
        bin_dir.mkdir()
        (bin_dir / "python").symlink_to(sys.executable)
        runner_temp = pathlib.Path(raw) / "runner-temp"
        runner_temp.mkdir()
        env = {**os.environ, "RUNNER_TEMP": str(runner_temp), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        for job in ("first", "second"):
            result = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True,
            )
            assert result.returncode == 0, f"the {job} job failed: {result.stderr[-600:]}"


test_config_check_runs_twice_in_one_temporary_folder()
print("PASS")
