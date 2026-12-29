"""Tests for the HDF5 age check (H5Watch) in the hourly job watch."""

import numpy as np
import pytest
import tables
from chandra_time import DateTime

import jobwatch
from jobwatch import hourly_watch


def write_ace_h5(path, times):
    """Write an ACE.h5-like file whose data table has the given CXC times."""
    rows = np.array(
        [(cxc_time, 1000.0) for cxc_time in times], dtype=[("time", "f8"), ("p3", "f8")]
    )
    with tables.open_file(path, mode="w") as h5:
        h5.create_table(h5.root, "data", rows)


def make_watch(tmp_path, monkeypatch):
    monkeypatch.setattr(hourly_watch, "SKA", str(tmp_path))
    watch = hourly_watch.H5Watch("arc3", 1, "ACE.h5")
    jobwatch.set_report_attrs([watch])
    return watch


@pytest.fixture
def h5_path(tmp_path):
    (tmp_path / "data" / "arc3").mkdir(parents=True)
    return tmp_path / "data" / "arc3" / "ACE.h5"


def test_recent_rows_pass(tmp_path, monkeypatch, h5_path):
    write_ace_h5(h5_path, [DateTime().secs - 600])
    watch = make_watch(tmp_path, monkeypatch)
    assert watch.ok is True
    assert watch.age < 1 / 24


def test_empty_table_fails_check_without_breaking_report(
    tmp_path, monkeypatch, h5_path
):
    """An ACE.h5 with no rows used to raise IndexError and stop the whole report."""
    write_ace_h5(h5_path, [])
    watch = make_watch(tmp_path, monkeypatch)
    assert watch.ok is False
    assert watch.age == float("inf")


def test_unreadable_file_fails_check_without_breaking_report(
    tmp_path, monkeypatch, h5_path
):
    h5_path.write_text("not an HDF5 file\n")
    watch = make_watch(tmp_path, monkeypatch)
    assert watch.ok is False
    assert watch.age == float("inf")
