"""A library with `protected: true` must never lose content.

Protection is a hard guarantee, enforced at every entry point that can
delete: the scheduled Sonarr/Radarr flows, the MediaCleaner library
processors, and the --free-up on-demand sweep.
"""
from unittest.mock import MagicMock, patch

import pytest

from app.media_cleaner import MediaCleaner
from app.schema import LibraryConfig, find_unknown_keys

PROTECTED_SHOW_LIBRARY = {
    "name": "Elijah's Shows",
    "sonarr": "Sonarr",
    "action_mode": "delete",
    "watch_status": "watched",
    "last_watched_threshold": 1,
    "protected": True,
}

PROTECTED_MOVIE_LIBRARY = {
    "name": "Movies",
    "radarr": "Radarr",
    "action_mode": "delete",
    "protected": True,
}


@pytest.fixture
def cleaner():
    config = MagicMock(settings={"plex": {"url": "http://plex", "token": "t"}})
    with patch("app.modules.plex_watch_provider.PlexServer"), \
         patch("app.media_cleaner.PlexServer"):
        return MediaCleaner(config)


class TestSchemaAcceptsProtected:
    def test_protected_defaults_to_false(self):
        library = LibraryConfig(name="TV Shows", sonarr="Sonarr", action_mode="delete")
        assert library.protected is False

    def test_protected_can_be_enabled(self):
        library = LibraryConfig(**PROTECTED_SHOW_LIBRARY)
        assert library.protected is True

    def test_protected_is_a_known_config_key(self):
        """validate_known_keys must not reject configs using `protected`."""
        settings = {"libraries": [PROTECTED_SHOW_LIBRARY, PROTECTED_MOVIE_LIBRARY]}
        assert find_unknown_keys(settings) == []


class TestMediaCleanerGuards:
    def test_process_library_protected_deletes_nothing(self, cleaner):
        sonarr_instance = MagicMock()
        all_data = [
            {"title": "Paw Patrol", "year": 2013, "seriesType": "standard",
             "statistics": {"episodeFileCount": 10, "sizeOnDisk": 123}}
        ]

        result = cleaner.process_library(
            PROTECTED_SHOW_LIBRARY, sonarr_instance, all_data
        )

        assert result == (0, [], [])
        sonarr_instance.del_series.assert_not_called()

    def test_process_library_movies_protected_deletes_nothing(self, cleaner):
        radarr_instance = MagicMock()

        result = cleaner.process_library_movies(
            PROTECTED_MOVIE_LIBRARY, radarr_instance
        )

        assert result == (0, [], [])
        radarr_instance.get_movies.assert_not_called()
        radarr_instance.del_movie.assert_not_called()

    @pytest.mark.parametrize("media_type", ["movie", "show"])
    def test_get_ordered_candidates_protected_is_empty(self, cleaner, media_type):
        """--free-up gathers candidates through get_ordered_candidates; a
        protected library must yield none without even opening Plex."""
        library = (
            PROTECTED_MOVIE_LIBRARY if media_type == "movie"
            else PROTECTED_SHOW_LIBRARY
        )
        cleaner.get_plex_library = MagicMock(
            side_effect=AssertionError("protected library touched Plex")
        )

        assert cleaner.get_ordered_candidates(library, MagicMock(), media_type) == []


class TestOnDemandSkipsProtected:
    def test_free_up_never_gathers_from_protected_libraries(self):
        from app.on_demand import OnDemandCleaner

        config = MagicMock()
        config.settings = {
            "dry_run": False,
            "libraries": [PROTECTED_SHOW_LIBRARY],
            "sonarr": [],
            "radarr": [],
            "plex": {"url": "http://plex", "token": "t"},
        }
        with patch("app.on_demand.PlexMediaServer", return_value=MagicMock()), \
             patch("app.on_demand.MediaCleaner", return_value=MagicMock()), \
             patch("app.on_demand.NotificationManager", return_value=MagicMock()):
            cleaner = OnDemandCleaner(config)
        cleaner.notifications.is_enabled.return_value = False
        cleaner.media_cleaner.get_ordered_candidates = MagicMock(
            side_effect=AssertionError("protected library produced candidates")
        )

        cleaner._gather_candidates([{"path": "/data"}], target_bytes=1000)

        cleaner.media_cleaner.get_ordered_candidates.assert_not_called()
        assert cleaner.libraries_processed == 0
        assert cleaner.libraries_failed == 0
