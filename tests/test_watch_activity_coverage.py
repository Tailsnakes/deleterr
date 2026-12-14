"""Partial watch activity must fail safe the same way empty activity does.

guard_empty_watch_activity already refused to act on ZERO watch activity.
The coverage extension refuses to act when activity exists but covers
less than min_watch_activity_coverage (default 50%) of the library's
items: a provider returning only some plays makes the uncovered items
look never-watched.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.media_cleaner import MediaCleaner, WatchDataError
from app.schema import LibraryConfig, find_unknown_keys


@pytest.fixture
def cleaner():
    config = MagicMock(settings={"plex": {"url": "http://plex", "token": "t"}})
    with patch("app.modules.plex_watch_provider.PlexServer"), \
         patch("app.media_cleaner.PlexServer"):
        return MediaCleaner(config)


def _items(count):
    return [
        SimpleNamespace(
            guid=f"plex://show/{i}", ratingKey=100 + i, type="show",
            title=f"Show {i}", year=2000 + i,
        )
        for i in range(count)
    ]


def _activity_for(items):
    return {
        item.guid: {"title": item.title, "year": item.year}
        for item in items
    }


def _plex_library(items):
    library = MagicMock()
    library.key = "2"
    library.totalSize = len(items)
    library.all.return_value = items
    return library


THRESHOLD_LIBRARY = {"name": "TV Shows", "last_watched_threshold": 1}


class TestCoverageGuard:
    def test_below_default_threshold_raises(self, cleaner):
        items = _items(4)
        activity = _activity_for(items[:1])  # 25% < 50%
        with pytest.raises(WatchDataError, match="covers only 1 of 4"):
            cleaner.guard_empty_watch_activity(
                THRESHOLD_LIBRARY, activity, 4, plex_library=_plex_library(items)
            )

    def test_above_threshold_passes(self, cleaner):
        items = _items(4)
        activity = _activity_for(items[:3])  # 75%
        cleaner.guard_empty_watch_activity(
            THRESHOLD_LIBRARY, activity, 4, plex_library=_plex_library(items)
        )

    def test_exactly_at_threshold_passes(self, cleaner):
        items = _items(4)
        activity = _activity_for(items[:2])  # exactly 50%
        cleaner.guard_empty_watch_activity(
            THRESHOLD_LIBRARY, activity, 4, plex_library=_plex_library(items)
        )

    def test_coverage_counts_rating_key_entries(self, cleaner):
        items = _items(4)
        activity = {
            str(item.ratingKey): {"title": item.title, "year": item.year}
            for item in items[:2]
        }
        cleaner.guard_empty_watch_activity(
            THRESHOLD_LIBRARY, activity, 4, plex_library=_plex_library(items)
        )

    def test_zero_activity_still_raises_the_zero_error(self, cleaner):
        items = _items(4)
        with pytest.raises(WatchDataError, match="No watch history returned"):
            cleaner.guard_empty_watch_activity(
                THRESHOLD_LIBRARY, {}, 4, plex_library=_plex_library(items)
            )

    def test_threshold_zero_disables_the_check(self, cleaner):
        library = {**THRESHOLD_LIBRARY, "min_watch_activity_coverage": 0}
        items = _items(4)
        cleaner.guard_empty_watch_activity(
            library, _activity_for(items[:1]), 4, plex_library=_plex_library(items)
        )

    def test_custom_threshold_boundary(self, cleaner):
        items = _items(4)
        activity = _activity_for(items[:1])  # 25%
        library = {**THRESHOLD_LIBRARY, "min_watch_activity_coverage": 0.25}
        cleaner.guard_empty_watch_activity(
            library, activity, 4, plex_library=_plex_library(items)
        )
        library = {**THRESHOLD_LIBRARY, "min_watch_activity_coverage": 0.3}
        with pytest.raises(WatchDataError):
            cleaner.guard_empty_watch_activity(
                library, activity, 4, plex_library=_plex_library(items)
            )

    def test_library_without_watch_rules_is_not_guarded(self, cleaner):
        library = {"name": "Movies", "added_at_threshold": 180}
        items = _items(4)
        cleaner.guard_empty_watch_activity(
            library, _activity_for(items[:1]), 4, plex_library=_plex_library(items)
        )

    def test_without_plex_library_coverage_is_not_checked(self, cleaner):
        # Backwards-compatible call shape: only the zero check applies.
        cleaner.guard_empty_watch_activity(THRESHOLD_LIBRARY, {"guid": {}}, 500)

    def test_process_flow_skips_library_below_coverage(self, cleaner):
        """get_ordered_candidates (the --free-up path) applies the brake:
        no candidates are produced and the rules engine never runs."""
        items = _items(4)
        plex_library = _plex_library(items)
        cleaner.get_plex_library = MagicMock(return_value=plex_library)
        cleaner.get_trakt_items = MagicMock(return_value={})
        cleaner.get_mdblist_items = MagicMock(return_value={})
        cleaner.get_show_activity = MagicMock(
            return_value=_activity_for(items[:1])
        )
        cleaner.process_library_rules = MagicMock(return_value=iter([{"title": "x"}]))

        with pytest.raises(WatchDataError):
            cleaner.get_ordered_candidates(
                THRESHOLD_LIBRARY, MagicMock(), "show", all_data=[]
            )
        cleaner.process_library_rules.assert_not_called()


class TestCoverageSchema:
    def test_default_is_one_half(self):
        library = LibraryConfig(name="TV Shows", sonarr="Sonarr", action_mode="delete")
        assert library.min_watch_activity_coverage == 0.5

    def test_custom_value_accepted(self):
        library = LibraryConfig(
            name="TV Shows", sonarr="Sonarr", action_mode="delete",
            min_watch_activity_coverage=0.25,
        )
        assert library.min_watch_activity_coverage == 0.25

    @pytest.mark.parametrize("value", [-0.1, 1.5])
    def test_out_of_range_rejected(self, value):
        with pytest.raises(Exception):
            LibraryConfig(
                name="TV Shows", sonarr="Sonarr", action_mode="delete",
                min_watch_activity_coverage=value,
            )

    def test_key_is_known_to_config_validation(self):
        settings = {"libraries": [{
            "name": "TV Shows", "sonarr": "Sonarr", "action_mode": "delete",
            "min_watch_activity_coverage": 0.4,
        }]}
        assert find_unknown_keys(settings) == []
