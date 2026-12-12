"""Tests here that are plain scripts (run them as ``python3 tests/<file>.py``):
they check at import time and end with sys.exit, which would stop pytest's
collection outright. CI runs them as scripts (.github/workflows/test.yml)."""

collect_ignore = [
    "test_announce_volumes.py",
    "test_announcement_players.py",
]
