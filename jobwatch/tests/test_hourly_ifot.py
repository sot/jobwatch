"""Tests for the iFOT file age checks in the hourly job watch."""

import pytest

import jobwatch
from jobwatch import hourly_watch


def test_ifot_file_watch_uses_task_folder(tmp_path, monkeypatch):
    """IfotFileWatch reads the newest file under $SKA/data/<task>/iFOT_events."""
    comm_dir = tmp_path / "data" / "arc3" / "iFOT_events" / "comm"
    comm_dir.mkdir(parents=True)
    for name in ["2026:362:12:00:00.000.rdb", "2026:362:12:10:00.000.rdb"]:
        (comm_dir / name).write_text("")
    monkeypatch.setattr(hourly_watch, "SKA", str(tmp_path))

    watch = hourly_watch.IfotFileWatch("arc3", 1, "comm")

    assert watch.filename == str(comm_dir / "2026:362:12:10:00.000.rdb")


@pytest.mark.parametrize(
    "make_folder", [True, False], ids=["empty folder", "no folder"]
)
def test_ifot_file_watch_without_files_is_reported_not_raised(
    tmp_path, monkeypatch, make_folder
):
    """With no iFOT files, the check fails on its own instead of breaking the report."""
    if make_folder:
        (tmp_path / "data" / "arc3" / "iFOT_events" / "eclipse").mkdir(parents=True)
    monkeypatch.setattr(hourly_watch, "SKA", str(tmp_path))

    watch = hourly_watch.IfotFileWatch("arc3", 1, "eclipse")

    assert watch.exists is False
    jobwatch.set_report_attrs([watch])
    assert watch.ok is False
