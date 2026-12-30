"""A per-stage HOME must not follow a symlink outside the configured work folder."""
import pathlib
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import config

root = pathlib.Path(tempfile.mkdtemp(prefix="stage-home-symlink--"))
work = root / "work"
outside = root / "outside"
work.mkdir()
outside.mkdir()
(work / "stage-home").symlink_to(outside, target_is_directory=True)
old_work, old_agent_home = config.CFG.work, config.CFG.agent_home
home = None
try:
    config.CFG.work = work
    config.CFG.agent_home = "per-stage"
    try:
        home = config.make_stage_home()
    except RuntimeError:
        pass
    else:
        assert home.resolve().is_relative_to(work.resolve()), (
            f"stage HOME resolved outside configured work: {home.resolve()}"
        )
finally:
    config.remove_stage_home(home)
    config.CFG.work, config.CFG.agent_home = old_work, old_agent_home
    shutil.rmtree(root)
