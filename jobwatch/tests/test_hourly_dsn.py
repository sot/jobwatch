"""Tests for the DSN summary checks in the hourly job watch."""

import time

import pytest

import jobwatch
from jobwatch.hourly_watch import HOURS, DsnUpcomingCommWatch


def write_dsn_summary(path, bot_times):
    """Write a minimal dsn_summary.yaml with the given BOT unix times."""
    lines = ["--- #YAML:1.0"]
    for bot_time in bot_times:
        lines += [
            "- bot_time:",
            "    label: BOT time",
            "    value: '{:.0f}'".format(bot_time),
        ]
    if not bot_times:
        lines.append("[]")
    path.write_text("\n".join(lines) + "\n")


def test_upcoming_comm_ok(tmp_path):
    yaml_path = tmp_path / "dsn_summary.yaml"
    now = time.time()
    write_dsn_summary(yaml_path, [now - 3 * 3600, now + 2 * 3600])
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is False
    # Age is the time since the last BOT: negative while a pass is upcoming
    assert -2.1 * HOURS < watch.age < -1.9 * HOURS
    jobwatch.set_report_attrs([watch])
    assert watch.ok is True


def test_no_upcoming_comm_is_stale(tmp_path):
    yaml_path = tmp_path / "dsn_summary.yaml"
    now = time.time()
    write_dsn_summary(yaml_path, [now - 5 * 3600, now - 3600])
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is True
    jobwatch.set_report_attrs([watch])
    assert watch.ok is False


def test_empty_schedule_is_stale(tmp_path):
    yaml_path = tmp_path / "dsn_summary.yaml"
    write_dsn_summary(yaml_path, [])
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is True


def test_zero_byte_file_is_stale(tmp_path):
    yaml_path = tmp_path / "dsn_summary.yaml"
    yaml_path.write_text("")
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is True


def test_perl_written_file(tmp_path):
    """Older Perl-written files have unquoted bot_time values (loaded as int)."""
    yaml_path = tmp_path / "dsn_summary.yaml"
    future = int(time.time() + 3600)
    yaml_path.write_text(
        "--- #YAML:1.0\n- bot_time:\n    label: BOT time\n    value: {}\n".format(
            future
        )
    )
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is False


def test_missing_file_is_not_ok(tmp_path):
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(tmp_path / "missing.yaml"))
    assert watch.exists is False
    jobwatch.set_report_attrs([watch])
    assert watch.ok is False


@pytest.mark.parametrize(
    "file_text",
    [
        "--- #YAML:1.0\n- bot_time:\n    label: BOT time\n    value: '17977",
        "--- #YAML:1.0\n- station:\n    label: Station\n    value: DSS-24\n",
        "--- #YAML:1.0\n- bot_time: [\n",
    ],
    ids=["half-written value", "no bot_time", "broken YAML"],
)
def test_unreadable_file_is_reported_not_raised(tmp_path, file_text):
    """A partly written or malformed file fails this check only.

    replan-central-dsn-summary overwrites the file in place, so the hourly watch
    can read it mid-write. That must not break the rest of the hourly report.
    """
    yaml_path = tmp_path / "dsn_summary.yaml"
    yaml_path.write_text(file_text)
    watch = DsnUpcomingCommWatch("dsn_summary", filename=str(yaml_path))
    assert watch.stale is True
    jobwatch.set_report_attrs([watch])
    assert watch.ok is False
