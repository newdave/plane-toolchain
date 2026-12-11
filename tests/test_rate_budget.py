"""The local sliding-window rate budget: waiting, sharing between processes, and the note."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from plane_toolchain import rate_budget
from plane_toolchain.rate_budget import RateBudget, Usage, budget_size, state_path


class FakeTime:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def make(tmp_path, budget=3, fake=None, usage=None):
    fake = fake or FakeTime()
    usage = usage or Usage()
    box = RateBudget(
        tmp_path / "state.json", budget, clock=fake.clock, sleep=fake.sleep, usage=usage
    )
    return box, fake, usage


def test_budget_size_defaults_and_bounds():
    assert budget_size({}) == 45
    assert budget_size({"PLANE_RATE_BUDGET": "30"}) == 30
    for bad in ("0", "61", "-1", "x", "", "4.5"):
        assert budget_size({"PLANE_RATE_BUDGET": bad}) == 45


def test_state_file_name_is_a_hash_of_the_workspace(tmp_path):
    path = state_path({"XDG_CACHE_HOME": str(tmp_path)}, "acme")
    assert path.parent == tmp_path / "plane-toolchain"
    assert "acme" not in path.name


def test_calls_within_the_budget_do_not_wait_and_carry_no_note(tmp_path):
    box, fake, usage = make(tmp_path, budget=20)
    for _ in range(3):
        asyncio.run(box.acquire())
    assert fake.slept == []
    assert usage.note() is None


def test_call_over_the_budget_waits_for_the_window_and_is_noted(tmp_path):
    box, fake, usage = make(tmp_path, budget=2)
    for _ in range(3):
        asyncio.run(box.acquire())
    assert sum(fake.slept) == pytest.approx(60.0, abs=0.1)
    assert usage.note() == {"used": 1, "budget": 2, "waited": 60}


def test_low_remaining_budget_is_noted_without_a_wait(tmp_path):
    box, _, usage = make(tmp_path, budget=12)
    for _ in range(3):
        asyncio.run(box.acquire())
    assert usage.note() == {"used": 3, "budget": 12, "waited": 0}


def test_retry_after_blocks_every_process_until_it_passes(tmp_path):
    first, fake, _ = make(tmp_path, budget=10)
    other, _, _ = make(tmp_path, budget=10, fake=fake)
    asyncio.run(first.acquire())
    first.exhaust(30)
    asyncio.run(other.acquire())
    assert sum(fake.slept) == pytest.approx(30.0, abs=0.1)


def test_state_holds_only_timestamps(tmp_path):
    box, _, _ = make(tmp_path)
    asyncio.run(box.acquire())
    state = json.loads((tmp_path / "state.json").read_text())
    assert set(state) == {"calls", "blocked_until"}
    assert all(isinstance(t, float) for t in state["calls"])
    assert oct((tmp_path / "state.json").stat().st_mode & 0o777) == "0o600"


def test_corrupt_state_is_replaced(tmp_path):
    (tmp_path / "state.json").write_text("not json")
    box, fake, _ = make(tmp_path)
    asyncio.run(box.acquire())
    assert fake.slept == []


def test_unusable_state_directory_falls_back_to_this_process(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rate_budget, "_warned", False)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    box = RateBudget(blocker / "sub" / "state.json", 2, usage=Usage())
    asyncio.run(box.acquire())
    asyncio.run(box.acquire())
    assert capsys.readouterr().err.count("counts this process only") == 1


def test_missing_fcntl_degrades_with_one_warning(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rate_budget, "fcntl", None)
    monkeypatch.setattr(rate_budget, "_warned", False)
    box = RateBudget(tmp_path / "state.json", 2, usage=Usage())
    asyncio.run(box.acquire())
    assert not (tmp_path / "state.json").exists()
    assert capsys.readouterr().err.count("counts this process only") == 1


WORKER = """
import asyncio, json, sys
from pathlib import Path
from plane_toolchain.rate_budget import RateBudget, Usage

box = RateBudget(Path(sys.argv[1]), int(sys.argv[2]), window=float(sys.argv[3]), usage=Usage())

async def run():
    return [await box.acquire() for _ in range(int(sys.argv[4]))]

print(json.dumps(asyncio.run(run())))
"""


@pytest.mark.skipif(os.name != "posix", reason="needs fcntl")
def test_a_burst_from_several_processes_stays_within_the_budget(tmp_path):
    budget, window = 5, 1.0
    path = tmp_path / "burst.json"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    workers = [
        subprocess.Popen(  # noqa: S603
            [sys.executable, "-I", "-c", WORKER, str(path), str(budget), str(window), "5"],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
            cwd=tmp_path,
        )
        for _ in range(4)
    ]
    times = sorted(t for w in workers for t in json.loads(w.communicate(timeout=60)[0]))
    assert all(w.returncode == 0 for w in workers)
    assert len(times) == 20
    for index, start in enumerate(times):
        assert sum(1 for t in times[index:] if t < start + window) <= budget
    assert times[-1] - times[0] >= 3 * window - 0.2
