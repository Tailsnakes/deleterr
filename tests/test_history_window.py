"""MediaCleaner threads a per-library history window to the watch provider.

The window is last_watched_threshold + 30 days of buffer: older plays
cannot change any decision for the library. Libraries without a
last_watched_threshold fetch the full history, exactly as before.
"""
import inspect
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from app.media_cleaner import HISTORY_WINDOW_BUFFER_DAYS, MediaCleaner
from app.modules.plex_watch_provider import PlexWatchProvider
from app.modules.tautulli import Tautulli
from app.modules.tracearr import Tracearr
from app.modules.watch_provider import WatchDataProvider


@pytest.fixture
def cleaner():
    config = MagicMock(settings={"plex": {"url": "http://plex", "token": "t"}})
    with patch("app.modules.plex_watch_provider.PlexServer"), \
         patch("app.media_cleaner.PlexServer"):
        media_cleaner = MediaCleaner(config)
    media_cleaner.watch_provider = MagicMock()
    media_cleaner.watch_provider.get_activity.return_value = {}
    return media_cleaner


def _plex_library():
    library = MagicMock(key="2")
    library.all.return_value = []
    return library


def test_window_is_threshold_plus_buffer(cleaner):
    library = {"name": "TV Shows", "last_watched_threshold": 1}
    before = datetime.now()
    cleaner.get_show_activity(library, _plex_library())
    after = datetime.now()

    since = cleaner.watch_provider.get_activity.call_args.kwargs["history_since"]
    expected_age = timedelta(days=1 + HISTORY_WINDOW_BUFFER_DAYS)
    assert before - expected_age <= since <= after - expected_age


def test_movie_activity_uses_the_same_window(cleaner):
    library = {"name": "Movies", "last_watched_threshold": 90}
    cleaner.get_movie_activity(library, _plex_library())

    since = cleaner.watch_provider.get_activity.call_args.kwargs["history_since"]
    age = datetime.now() - since
    assert timedelta(days=119) < age < timedelta(days=121)


def test_no_threshold_means_no_window(cleaner):
    library = {"name": "Movies", "watch_status": "unwatched"}
    cleaner.get_movie_activity(library, _plex_library())

    assert cleaner.watch_provider.get_activity.call_args.kwargs["history_since"] is None


def test_unparseable_threshold_means_no_window(cleaner):
    library = {"name": "Movies", "last_watched_threshold": "soon"}
    cleaner.get_movie_activity(library, _plex_library())

    assert cleaner.watch_provider.get_activity.call_args.kwargs["history_since"] is None


class TestProvidersAcceptTheWindow:
    """Every watch provider must accept history_since so MediaCleaner can
    pass it unconditionally."""

    @pytest.mark.parametrize("cls", [PlexWatchProvider, Tautulli, Tracearr])
    def test_get_activity_signature(self, cls):
        assert "history_since" in inspect.signature(cls.get_activity).parameters

    def test_protocol_signature(self):
        assert "history_since" in inspect.signature(
            WatchDataProvider.get_activity
        ).parameters

    def test_tautulli_ignores_the_window(self):
        tautulli = Tautulli.__new__(Tautulli)
        tautulli._fetch_history_data = MagicMock(return_value=[])
        assert tautulli.get_activity(
            "1", history_since=datetime(2025, 1, 1)
        ) == {}
