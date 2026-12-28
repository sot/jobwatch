"""Shared test setup for jobwatch."""

import os

# hourly_watch reads $SKA when it is imported. Give it a placeholder so the tests
# can be collected without a Ska environment; tests that need real paths set their
# own via monkeypatch.
os.environ.setdefault("SKA", "/proj/sot/ska")
