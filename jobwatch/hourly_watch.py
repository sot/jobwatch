#!/usr/bin/env python

import argparse
import os
import time
from datetime import datetime
from glob import glob

import pytz
import requests
import tables
import yaml
from chandra_time import DateTime

import jobwatch
from jobwatch import FileWatch, JobWatch, make_html_report, set_report_attrs

SKA = os.environ["SKA"]
HOURS = 1 / 24.0
FILEDIR = os.path.dirname(__file__)


def get_options():
    parser = argparse.ArgumentParser(description="Hourly status monitor")
    parser.add_argument("--date-now", help="Processing date")
    parser.add_argument(
        "--jobs", default="ska", help='Jobs to watch ("ska" | "mta", default="ska"'
    )
    parser.add_argument("--rootdir", default=".", help="Output root directory")
    parser.add_argument("--email", action="store_true", help="Send email report")
    parser.add_argument("--loud", action="store_true", help="Run loudly")
    args = parser.parse_args()
    return args


# Ska-specific watchers
class SkaURLWatch(JobWatch):
    def __init__(
        self,
        task,
        maxage_hours,
        url=None,
    ):
        self.type = "URL"
        self.basename = url
        super(SkaURLWatch, self).__init__(task, url, maxage=maxage_hours * HOURS)

    @property
    def headers(self):
        if not hasattr(self, "_headers"):
            try:
                response = requests.get(self.basename)
            except Exception:
                self._exists = False
                self._headers = None
            else:
                self._exists = response.ok
                self._headers = response.headers
        return self._headers

    @property
    def exists(self):
        if not hasattr(self, "_exists"):
            self._exists = self.headers is not None
        return self._exists

    @property
    def age(self):
        if not hasattr(self, "_age"):
            if self.headers is not None:
                if "last-modified" in self.headers:
                    time_header = "last-modified"
                else:
                    time_header = "date"
                # Parse the time including time zone. Make a new datetime object corresponding
                # to the parsed time, then make a new datetime object for NOW in the same time
                # zone.  Finally subtract the two to get an age.
                tm = time.strptime(
                    self.headers[time_header], "%a, %d %b %Y %H:%M:%S %Z"
                )
                dtm_url = datetime(
                    tm.tm_year,
                    tm.tm_mon,
                    tm.tm_mday,
                    tm.tm_hour,
                    tm.tm_min,
                    tm.tm_sec,
                    tzinfo=pytz.timezone(tm.tm_zone),
                )
                # Current local time;  .astimezone() makes this explicitly tz-aware
                dtm_now_local = datetime.now().astimezone()
                tzinfo_local = dtm_now_local.tzinfo

                # Convert URL time to local (needed for filetime and filedate)
                dtm_url_local = dtm_url.astimezone(tzinfo_local)

                self.filetime = time.mktime(dtm_url_local.timetuple())
                self.filedate = time.ctime(self.filetime)
                self._age = (dtm_now_local - dtm_url_local).total_seconds() / 86400
            else:
                self._age = None
        return self._age

    @property
    def filelines(self):
        return []


class SkaWebWatch(FileWatch):
    def __init__(
        self,
        task,
        maxage_hours,
        basename,
        filename=SKA + "/www/ASPECT/{task}/{basename}",
    ):
        self.basename = basename
        super(SkaWebWatch, self).__init__(task, maxage_hours * HOURS, filename)


class SkaFileWatch(FileWatch):
    def __init__(
        self, task, maxage_hours, basename, filename=SKA + "/data/{task}/{basename}"
    ):
        self.basename = basename
        super(SkaFileWatch, self).__init__(task, maxage_hours * HOURS, filename)


class NonSkaFileWatch(FileWatch):
    def __init__(self, task, maxage_hours, filename):
        self.basename = filename
        super(NonSkaFileWatch, self).__init__(task, maxage_hours * HOURS, filename)


class IfotFileWatch(FileWatch):
    """Watch the age of the newest iFOT query file Replan Central has fetched.

    Replan Central writes each iFOT query result to
    ``$SKA/data/<task>/iFOT_events/<ifotbasename>/<YYYY:DOY:HH:MM:SS>.rdb``; this
    checks that the newest file (last by name) is less than ``maxage_hours`` old. A
    folder with no files is reported as missing.

    Examples
    --------
    >>> watch = IfotFileWatch("arc3", 1, "comm")  # doctest: +SKIP
    >>> watch.stale  # doctest: +SKIP
    False
    """

    def __init__(self, task, maxage_hours, ifotbasename):
        ifot_root = os.path.join(SKA, "data", task, "iFOT_events")
        ifot_files_pattern = os.path.join(ifot_root, ifotbasename, "*")
        ifot_files = sorted(glob(ifot_files_pattern))
        # Watch the newest file. With no files, watch the pattern itself, which does
        # not exist, so the check is reported as missing instead of the whole report
        # failing.
        filename = ifot_files[-1] if ifot_files else ifot_files_pattern
        self.basename = ifotbasename
        super(IfotFileWatch, self).__init__(task, maxage_hours * HOURS, filename)
        self.type = "iFOT query"


class H5Watch(JobWatch):
    def __init__(
        self,
        task,
        maxage_hours,
        filename=None,
    ):
        self.type = "H5File"
        full_filename = os.path.join(SKA, "data", task, filename)
        self.basename = os.path.basename(filename)
        super(H5Watch, self).__init__(task, full_filename, maxage=maxage_hours * HOURS)

    @property
    def filelines(self):
        return []

    @property
    def age(self):
        """Days since the last row's time; inf for an empty or unreadable file.

        An infinite age fails this check without stopping the rest of the report.
        """
        if not hasattr(self, "_age"):
            try:
                with tables.open_file(self.filename, mode="r") as h5:
                    times = h5.root.data.col("time")
            except (OSError, tables.NoSuchNodeError, tables.HDF5ExtError, KeyError):
                times = []
            if len(times) > 0:
                self.filetime = DateTime(times[-1]).unix
                self.filedate = time.ctime(self.filetime)
                self._age = (time.time() - self.filetime) / 86400.0
            else:
                self._age = float("inf")
        return self._age


# Latest plausible BOT unix time (year 3000); larger values are taken as bad data
LATEST_UNIX_TIME = 32503680000


class DsnUpcomingCommWatch(JobWatch):
    """Watch that dsn_summary.yaml lists a DSN comm pass with BOT in the future.

    The "age" is the time since the next upcoming BOT, so it is negative while a
    pass is still to come and the date shown is that pass's BOT. With no pass to
    come it is the time since the last BOT, so with the default ``maxage_hours=0``
    the watch fails when no pass is upcoming: an empty or past-only schedule. Values are
    read from the ``bot_time`` field (unix seconds), which may be quoted (written by
    replan-central-dsn-summary) or not (older Perl-written files).

    A file that can't be read or parsed (e.g. read while being rewritten), or with a
    ``bot_time`` that is not a plausible unix time, also fails this check, rather
    than stopping the whole report.

    Examples
    --------
    >>> watch = DsnUpcomingCommWatch("dsn_summary")  # doctest: +SKIP
    >>> watch.stale  # False while a pass is still to come  # doctest: +SKIP
    False
    """

    def __init__(
        self, task, maxage_hours=0, filename=SKA + "/data/{task}/dsn_summary.yaml"
    ):
        self.type = "DSN schedule"
        self.basename = "next DSN comm in " + os.path.basename(filename)
        super(DsnUpcomingCommWatch, self).__init__(
            task, filename, maxage=maxage_hours * HOURS
        )

    @property
    def filelines(self):
        return []

    @property
    def age(self):
        if not hasattr(self, "_age"):
            now = time.time()
            try:
                with open(self.filename) as dsn_summary_file:
                    comm_passes = yaml.safe_load(dsn_summary_file) or []
                bot_times = [
                    float(comm_pass["bot_time"]["value"]) for comm_pass in comm_passes
                ]
                # Also rejects nan and inf, which time.ctime can't convert
                if not all(0 < bot_time < LATEST_UNIX_TIME for bot_time in bot_times):
                    raise ValueError("bot_time not a plausible unix time")
                upcoming_bot_times = [
                    bot_time for bot_time in bot_times if bot_time > now
                ]
                # The next BOT if any is upcoming, else the last one (max of no
                # passes raises ValueError: an empty schedule)
                self.filetime = (
                    min(upcoming_bot_times) if upcoming_bot_times else max(bot_times)
                )
                self.filedate = time.ctime(self.filetime)
            except (
                OSError,
                yaml.YAMLError,
                KeyError,
                TypeError,
                ValueError,
                OverflowError,
            ):
                # No passes, or an unreadable file: always stale
                self.filetime = None
                self.filedate = None
                self._age = float("inf")
            else:
                self._age = (now - self.filetime) / 86400.0
        return self._age


def main():

    args = get_options()
    jobwatch.LOUD = args.loud

    if args.jobs == "ska":
        jws = [
            SkaURLWatch("kadi", 1, "https://kadi.cfa.harvard.edu"),
            SkaFileWatch("kadi", 1, "cmd_events.csv"),
        ]
    elif args.jobs == "mta":
        jws = [
            SkaURLWatch("arc3", 1, "http://cxc.harvard.edu/mta/ASPECT/arc3/index.html"),
            SkaURLWatch(
                "arc3", 1, "http://cxc.harvard.edu/mta/ASPECT/arc3/timeline.png"
            ),
            SkaURLWatch(
                "arc3", 20, "http://cxc.harvard.edu/mta/ASPECT/arc3/ACE_5min.gif"
            ),
            # SkaURLWatch('arc', 2, 'http://cxc.harvard.edu/mta/ASPECT/arc/GOES_5min.gif'),
            # SkaURLWatch('arc', 2, 'http://cxc.harvard.edu/mta/ASPECT/arc/GOES_xray.gif'),
            # SkaURLWatch('arc', 1, 'http://cxc.harvard.edu/mta/ASPECT/arc/hrc_shield.png'),
            H5Watch("arc3", 1, "ACE.h5"),
            # H5Watch('arc', 1, 'hrc_shield.h5'),
            # H5Watch('arc', 1, 'GOES_X.h5'),
            IfotFileWatch("arc3", 1, "comm"),
            IfotFileWatch("arc3", 1, "eclipse"),
            IfotFileWatch("arc3", 1, "grating"),
            IfotFileWatch("arc3", 1, "load_segment"),
            IfotFileWatch("arc3", 1, "maneuver"),
            IfotFileWatch("arc3", 1, "momentum_mon"),
            IfotFileWatch("arc3", 1, "or_er"),
            IfotFileWatch("arc3", 1, "radmon"),
            IfotFileWatch("arc3", 1, "safe"),
            IfotFileWatch("arc3", 1, "sim"),
            IfotFileWatch("arc3", 1, "sun_pos_mon"),
            # DSN summary, written every 10 min by the replan_central arc task
            SkaFileWatch("dsn_summary", 1, "dsn_summary.yaml"),
            DsnUpcomingCommWatch("dsn_summary"),
            NonSkaFileWatch(
                "mta snapshot", 1, "/data/mta4/www/Snapshot/chandra.snapshot"
            ),
            SkaWebWatch("arc3", 1, "index.html"),
            SkaWebWatch("arc3", 1, "chandra.snapshot"),
            # SkaWebWatch('arc', 1, 'hrc_shield.png'),
            # SkaWebWatch('arc', 2, 'GOES_xray.gif'),
            # SkaWebWatch('arc', 2, 'GOES_5min.gif'),
            SkaWebWatch("arc3", 20, "ACE_5min.gif"),
        ]
    else:
        raise ValueError('jobs argument must be either "ska" or "mta"')

    set_report_attrs(jws)
    # Are all the reports OK?
    report_ok = all(j.ok for j in jws)
    errors = [job.basename for job in jws if not job.ok]
    # Set the age strings manually to display in hours
    for jw in jws:
        jw.age_str = "{:.2f}".format(jw.age / HOURS) if jw.exists else "None"
    index_html = make_html_report(
        jws,
        args.rootdir,
        index_template=os.path.join(FILEDIR, "hourly_template.html"),
        just_status=True,
    )

    if args.jobs == "ska":
        recipients = ["aca@cfa.harvard.edu"]
    elif args.jobs == "mta":
        recipients = ["aca@cfa.harvard.edu", "mtadude@cfa.harvard.edu"]

    if args.email and not report_ok:
        jobwatch.sendmail(
            recipients,
            index_html,
            args.date_now,
            subject="{} {} Week {} errors: {}".format(
                args.jobs.upper(),
                time.strftime("%Y", time.localtime()),
                time.strftime("%W", time.localtime()),
                ", ".join(errors),
            ),
        )


if __name__ == "__main__":
    main()
