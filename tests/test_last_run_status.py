"""last_run.json is written after every run, and run notifications only
fire when there is something to report (a deletion or a failure)."""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.deleterr import Deleterr
from app.media_cleaner import ConfigurationError
from app.modules.notifications import DeletedItem, RunResult
from app.state import StateManager


class TestStateManagerLastRun:
    def test_write_last_run_lands_next_to_state_file(self, tmp_path):
        manager = StateManager(str(tmp_path / ".deleterr_state.json"))
        status = {"outcome": "success", "totals": {"deleted": 3}}

        manager.write_last_run(status)

        written = json.loads((tmp_path / "last_run.json").read_text())
        assert written == status
        assert manager.last_run_path == str(tmp_path / "last_run.json")

    def test_write_last_run_failure_does_not_raise(self, tmp_path):
        manager = StateManager(str(tmp_path / "missing-dir" / "state.json"))
        # The directory does not exist: writing must be logged, not raised.
        manager.write_last_run({"outcome": "success"})


def _build_deleterr(tmp_path, cleaner, libraries, dry_run=False):
    config = MagicMock()
    config.settings = {
        "dry_run": dry_run,
        "plex": {"url": "http://plex", "token": "t"},
        "radarr": [{"name": "movies", "url": "http://radarr", "api_key": "k"}],
        "sonarr": [],
        "libraries": libraries,
    }
    state_manager = StateManager(str(tmp_path / ".deleterr_state.json"))
    with patch("app.deleterr.MediaCleaner", return_value=cleaner), \
         patch("app.deleterr.PlexMediaServer", return_value=MagicMock()), \
         patch("app.deleterr.StateManager", side_effect=lambda: state_manager), \
         patch("app.deleterr.DRadarr", return_value=MagicMock()), \
         patch("app.deleterr.DSonarr", return_value=MagicMock()):
        return Deleterr(config)


def _read_status(tmp_path):
    return json.loads((tmp_path / "last_run.json").read_text())


class TestDeleterrWritesLastRun:
    def test_successful_run_status(self, tmp_path):
        cleaner = MagicMock()
        movie = {"title": "Movie", "year": 2001, "sizeOnDisk": 100}
        preview = {"title": "Next", "year": 2002, "sizeOnDisk": 50}
        cleaner.process_library_movies.return_value = (100, [movie], [preview])

        run = _build_deleterr(tmp_path, cleaner, [{"name": "Movies", "radarr": "movies"}])

        status = _read_status(tmp_path)
        assert status["outcome"] == "success"
        assert status["dry_run"] is False
        assert status["start_time"] and status["end_time"]
        (library,) = status["libraries"]
        assert library["name"] == "Movies"
        assert library["status"] == "processed"
        assert library["deleted"] == 1
        assert library["candidates"] == 2
        assert status["totals"] == {
            "processed": 1, "failed": 0, "deleted": 1, "candidates": 2,
        }
        assert status["errors"] == []
        assert run.libraries_processed == 1

    def test_failed_run_status(self, tmp_path):
        cleaner = MagicMock()
        cleaner.process_library_movies.side_effect = TimeoutError("Service unavailable")

        _build_deleterr(tmp_path, cleaner, [{"name": "Movies", "radarr": "movies"}])

        status = _read_status(tmp_path)
        assert status["outcome"] == "failure"
        (library,) = status["libraries"]
        assert library["status"] == "failed"
        assert status["totals"]["failed"] == 1
        assert status["errors"][0]["library"] == "Movies"
        assert "Service unavailable" in status["errors"][0]["error"]

    def test_partial_run_status(self, tmp_path):
        cleaner = MagicMock()
        movie = {"title": "Movie", "year": 2001, "sizeOnDisk": 100}
        cleaner.process_library_movies.side_effect = [
            (100, [movie], []),
            TimeoutError("Service unavailable"),
        ]
        libraries = [
            {"name": "Good", "radarr": "movies"},
            {"name": "Bad", "radarr": "movies"},
        ]

        _build_deleterr(tmp_path, cleaner, libraries)

        status = _read_status(tmp_path)
        assert status["outcome"] == "partial"
        assert [lib["status"] for lib in status["libraries"]] == ["processed", "failed"]


@pytest.fixture
def deleterr():
    with patch("app.deleterr.MediaCleaner", return_value=MagicMock()), \
         patch("app.deleterr.PlexMediaServer", return_value=MagicMock()), \
         patch("app.deleterr.StateManager", return_value=MagicMock()):
        yield Deleterr(MagicMock())


def _mock_manager(deleterr):
    manager = MagicMock()
    manager.is_enabled.return_value = True
    manager.send_run_summary.return_value = True
    manager.send_run_failure.return_value = True
    deleterr.notifications = manager
    deleterr.run_result = RunResult(is_dry_run=False)
    deleterr.library_failures = []
    deleterr.libraries_failed = 0
    deleterr.libraries_processed = 0
    deleterr.configuration_failures = 0
    deleterr.notification_sent = False
    return manager


class TestNotificationTriggers:
    def test_quiet_run_sends_nothing(self, deleterr):
        manager = _mock_manager(deleterr)

        deleterr._send_notification()

        manager.send_run_summary.assert_not_called()
        manager.send_run_failure.assert_not_called()
        assert deleterr.notification_sent is False

    def test_run_with_deletions_notifies(self, deleterr):
        manager = _mock_manager(deleterr)
        deleterr.run_result.add_deleted(DeletedItem(
            title="Movie", year=2001, media_type="movie", size_bytes=100,
            library_name="Movies", instance_name="movies",
        ))

        deleterr._send_notification()

        manager.send_run_summary.assert_called_once_with(deleterr.run_result)
        manager.send_run_failure.assert_not_called()
        assert deleterr.notification_sent is True

    def test_run_with_library_failure_notifies(self, deleterr):
        manager = _mock_manager(deleterr)
        deleterr._handle_library_failure("Movies", TimeoutError("Service unavailable"))

        deleterr._send_notification()

        manager.send_run_summary.assert_called_once()
        manager.send_run_failure.assert_not_called()

    def test_fatal_run_uses_failure_notification(self, deleterr):
        manager = _mock_manager(deleterr)
        deleterr._handle_library_failure("Movies", ConfigurationError("Invalid sort field"))

        deleterr._send_notification()

        manager.send_run_failure.assert_called_once()
        manager.send_run_summary.assert_not_called()

    def test_notification_failure_does_not_affect_run(self, deleterr):
        manager = _mock_manager(deleterr)
        manager.send_run_summary.side_effect = RuntimeError("provider down")
        deleterr.run_result.add_deleted(DeletedItem(
            title="Movie", year=2001, media_type="movie", size_bytes=100,
            library_name="Movies", instance_name="movies",
        ))

        deleterr._send_notification()  # must not raise

        assert deleterr.notification_sent is False
