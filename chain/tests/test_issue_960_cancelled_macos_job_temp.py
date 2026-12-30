"""#960: a cancelled macOS job must not leave setup state for the next job."""
import os
import pathlib
import re
import subprocess
import tempfile
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[2]
CI = ROOT / ".github/workflows/ci.yml"
STEP_NAME = "Python and a throwaway HOME on the self-hosted Mac"


def test_setup_step_clears_state_left_by_the_previous_job():
    workflow = CI.read_text(encoding="utf-8")
    step = re.search(
        rf"(?ms)^      - name: {re.escape(STEP_NAME)}\n(.*?)(?=^      - name: |\Z)",
        workflow,
    )
    assert step, "ci.yml has no self-hosted Mac Python setup step"
    run = re.search(r"(?m)^        run: \|\n((?:^          .*\n?)+)", step.group(1))
    assert run, "the self-hosted Mac Python setup step has no run script"
    script = textwrap.dedent(run.group(1)).replace('"${{ matrix.python }}"', '"3.14"')

    with tempfile.TemporaryDirectory(prefix="issue-960-") as raw:
        runner_temp = pathlib.Path(raw)
        bin_dir = runner_temp / "bin"
        bin_dir.mkdir()
        fake_uv = bin_dir / "uv"
        fake_uv.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            "clear=no\n"
            "target=\n"
            "for arg do\n"
            "  if [ \"$arg\" = --clear ]; then clear=yes; fi\n"
            "  target=$arg\n"
            "done\n"
            "if [ -d \"$target\" ]; then\n"
            "  if [ \"$clear\" != yes ]; then\n"
            "    printf 'A virtual environment already exists at: %s\\n' \"$target\" >&2\n"
            "    exit 2\n"
            "  fi\n"
            "  mv \"$target\" \"$target.previous.$$\"\n"
            "fi\n"
            "mkdir -p \"$target\"\n",
            encoding="utf-8",
        )
        fake_uv.chmod(0o755)
        env = os.environ.copy()
        env.update({
            "RUNNER_TEMP": str(runner_temp),
            "GITHUB_PATH": str(runner_temp / "github-path"),
            "GITHUB_ENV": str(runner_temp / "github-env"),
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
        })

        first = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", script], env=env, capture_output=True, text=True, check=False,
        )
        assert first.returncode == 0, "setup step failed on first run"

        leftover = runner_temp / "home" / "left by cancelled job"
        leftover.parent.mkdir(parents=True, exist_ok=True)
        leftover.write_text("stale state", encoding="utf-8")
        second = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", script], env=env, capture_output=True, text=True, check=False,
        )
        assert second.returncode == 0, (
            "setup step failed on second run: " + second.stderr.replace(str(runner_temp), "$RUNNER_TEMP").strip()
        )
        assert not leftover.exists(), "the second run reused the previous job's throwaway HOME"
        assert (runner_temp / "home").is_dir(), "the second run did not create a fresh throwaway HOME"


test_setup_step_clears_state_left_by_the_previous_job()
print("PASS")
