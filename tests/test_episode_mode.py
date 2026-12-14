"""Episode mode: delete individual watched episodes, keep the series.

Upstream Deleterr deletes whole series. With `episode_mode: true` on a
Sonarr library, only episode files whose episodes were all watched at
least `last_watched_threshold` days ago are deleted; each deleted
episode is unmonitored in Sonarr so it is not re-grabbed, and the
series itself is never removed or unmonitored.
"""
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.media_cleaner import MediaCleaner
from app.schema import LibraryConfig, find_unknown_keys
from app.validation import describe_library

EPISODE_LIBRARY = {
    "name": "TV Shows",
    "sonarr": "Sonarr",
    "action_mode": "delete",
    "watch_status": "watched",
    "last_watched_threshold": 1,
    "max_actions_per_run": 10,
    "episode_mode": True,
}


class TestEpisodeModeSchema:
    def test_episode_mode_defaults_to_false(self):
        library = LibraryConfig(name="TV Shows", sonarr="Sonarr", action_mode="delete")
        assert library.episode_mode is False

    def test_episode_mode_accepted_for_sonarr(self):
        library = LibraryConfig(**EPISODE_LIBRARY)
        assert library.episode_mode is True

    def test_episode_mode_rejected_for_radarr(self):
        with pytest.raises(ValidationError, match="episode_mode"):
            LibraryConfig(
                name="Movies",
                radarr="Radarr",
                action_mode="delete",
                episode_mode=True,
            )

    def test_episode_mode_is_a_known_config_key(self):
        settings = {"libraries": [EPISODE_LIBRARY]}
        assert find_unknown_keys(settings) == []


class TestDescribeLibraryEpisodeMode:
    def test_validate_plan_shows_episode_mode(self):
        line = describe_library(EPISODE_LIBRARY)
        assert "episode_mode" in line
        assert "series is kept" in line

    def test_validate_plan_notes_leaving_soon_ignored(self):
        library = dict(EPISODE_LIBRARY, leaving_soon={"collection": {"name": "LS"}})
        line = describe_library(library)
        assert "leaving_soon IGNORED in episode mode" in line

    def test_validate_plan_leaving_soon_unchanged_without_episode_mode(self):
        library = {
            "name": "TV Shows",
            "sonarr": "Sonarr",
            "action_mode": "delete",
            "leaving_soon": {"collection": {"name": "LS"}},
        }
        line = describe_library(library)
        assert "leaving_soon enabled" in line
        assert "episode_mode" not in line


# ---------------------------------------------------------------------------
# Episode flow (MediaCleaner.process_library with episode_mode on)
# ---------------------------------------------------------------------------

def _plex_episode(guid, rating_key, season, number, title):
    ep = MagicMock()
    ep.type = "episode"
    ep.guid = guid
    ep.ratingKey = rating_key
    ep.seasonNumber = season
    ep.episodeNumber = number
    ep.title = title
    ep.year = 2024
    return ep


def _plex_show(episodes, collections=()):
    show = MagicMock()
    show.type = "show"
    show.guid = "plex://show/abc"
    show.guids = []
    show.ratingKey = 100
    show.title = "Test Show"
    show.year = 2019
    show.collections = [MagicMock(tag=name) for name in collections]
    show.addedAt = datetime(2015, 1, 1)
    show.episodes.return_value = list(episodes)
    return show


def _sonarr_episode(ep_id, season, number, file_id):
    """One Sonarr episode in the REAL API shape.

    An episode resource carries only ``episodeFileId`` - it does NOT
    embed an ``episodeFile`` object. The file's size lives on the
    separate episodeFile resource (see ``_sonarr``'s get_episode_file).
    (Regression: the original mocks embedded episodeFile with a size,
    which hid the fact that real runs always read size 0.)
    """
    return {
        "id": ep_id,
        "seriesId": 10,
        "seasonNumber": season,
        "episodeNumber": number,
        "title": f"Episode {number}",
        "episodeFileId": file_id,
        "monitored": True,
    }


SONARR_SHOW = {
    "id": 10,
    "title": "Test Show",
    "year": 2019,
    "alternateTitles": [],
    "tvdbId": 95011,
    "seriesType": "standard",
    "path": "/tv/Test Show",
    "statistics": {"episodeFileCount": 3, "sizeOnDisk": 3000},
}

DAYS_AGO_30 = datetime.now() - timedelta(days=30)


def _activity_entry(last_watched, title="Test Show", year=2019):
    return {"last_watched": last_watched, "title": title, "year": year}


@pytest.fixture
def episode_cleaner():
    config = MagicMock(
        settings={"plex": {"url": "http://plex", "token": "t"}, "dry_run": False}
    )
    with patch("app.modules.plex_watch_provider.PlexServer"), \
         patch("app.media_cleaner.PlexServer"):
        cleaner = MediaCleaner(config)
    cleaner.deletion_manifest = MagicMock()
    return cleaner


def _wire_cleaner(cleaner, plex_show, episode_activity):
    """Point the cleaner at one Plex show and the given episode activity.

    Show-level activity always covers the show (the coverage brake must
    not interfere with these tests).
    """
    plex_library = MagicMock(key=2, totalSize=1)
    plex_library.all.return_value = [plex_show]
    cleaner.get_plex_library = MagicMock(return_value=plex_library)

    provider = MagicMock()
    provider.get_activity.return_value = {
        "plex://show/abc": _activity_entry(DAYS_AGO_30),
        "100": _activity_entry(DAYS_AGO_30),
    }
    provider.get_episode_activity.return_value = episode_activity
    cleaner.watch_provider = provider
    return plex_library


def _sonarr(episodes, file_sizes=None):
    """Sonarr mock serving episodes and the episodeFile resource.

    ``file_sizes`` maps episodeFileId -> size in bytes. The mock's
    get_episode_file answers with the real episodeFile resource shape
    ({"id", "size", "path"}); IDs missing from an explicitly given
    mapping answer with a resource that has no size.
    """
    sonarr = MagicMock()
    sonarr.get_episode.return_value = list(episodes)

    def _get_episode_file(file_id):
        if file_sizes is None:
            return {"id": file_id, "size": 1000, "path": f"/tv/file-{file_id}.mkv"}
        if file_id in file_sizes:
            return {
                "id": file_id,
                "size": file_sizes[file_id],
                "path": f"/tv/file-{file_id}.mkv",
            }
        return {"id": file_id, "path": f"/tv/file-{file_id}.mkv"}

    sonarr.get_episode_file.side_effect = _get_episode_file
    return sonarr


def _manifest_calls(cleaner):
    return [
        call.kwargs for call in cleaner.deletion_manifest.record.call_args_list
    ]


class TestEpisodeFlow:
    def test_watched_long_ago_episode_deleted_and_unmonitored(
        self, episode_cleaner
    ):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
            _plex_episode("plex://episode/e2", 502, 1, 2, "Second"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "plex://episode/e1": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr(
            [
                _sonarr_episode(1001, 1, 1, 900),
                _sonarr_episode(1002, 1, 2, 901),
            ],
            file_sizes={900: 111, 901: 222},
        )

        saved, deleted, _preview = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        # Only the watched episode's file is deleted; it is then unmonitored
        sonarr.del_episode_file.assert_called_once_with(900)
        # Its size came from the episodeFile resource, fetched by ID;
        # the ineligible episode's file is never fetched
        sonarr.get_episode_file.assert_called_once_with(900)
        sonarr.upd_episode_monitor.assert_called_once_with([1001], False)
        # The series itself is never removed
        sonarr.del_series.assert_not_called()
        assert saved == 111
        assert len(deleted) == 1
        assert deleted[0]["statistics"]["sizeOnDisk"] == 111
        # Manifest carries the full episode record
        (entry,) = _manifest_calls(episode_cleaner)
        assert entry["media_type"] == "episode"
        assert entry["series_title"] == "Test Show"
        assert entry["series_id"] == 10
        assert entry["season_number"] == 1
        assert entry["episode_number"] == 1
        assert entry["episode_title"] == "Episode 1"
        assert entry["episode_file_id"] == 900
        assert entry["arr_id"] == 1001
        assert entry["size_bytes"] == 111
        assert entry["dry_run"] is False

    def test_recently_watched_episode_is_not_a_candidate(self, episode_cleaner):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(datetime.now(), title="Pilot", year=2024),
        })
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert (saved, deleted) == (0, [])
        sonarr.del_episode_file.assert_not_called()
        sonarr.upd_episode_monitor.assert_not_called()

    def test_unwatched_episode_is_not_a_candidate(self, episode_cleaner):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {})
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert (saved, deleted) == (0, [])
        sonarr.del_episode_file.assert_not_called()

    def test_plex_unmatched_episode_is_not_a_candidate(self, episode_cleaner):
        """Sonarr has S01E03 but Plex does not: no confident match, no delete."""
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr([
            _sonarr_episode(1001, 1, 1, 900),
            _sonarr_episode(1003, 1, 3, 903),
        ])

        _saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        sonarr.del_episode_file.assert_called_once_with(900)
        assert len(deleted) == 1

    def test_ambiguous_plex_match_is_not_a_candidate(self, episode_cleaner):
        """Two Plex episodes claim S01E01: the match is not confident."""
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
            _plex_episode("plex://episode/e1b", 511, 1, 1, "Pilot (alt)"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
            "511": _activity_entry(DAYS_AGO_30, title="Pilot (alt)", year=2024),
        })
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        _saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert deleted == []
        sonarr.del_episode_file.assert_not_called()

    def test_multi_episode_file_needs_every_episode_eligible(
        self, episode_cleaner
    ):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
            _plex_episode("plex://episode/e2", 502, 1, 2, "Second"),
        ])
        # Only E1 watched; both episodes share file 900
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr([
            _sonarr_episode(1001, 1, 1, 900),
            _sonarr_episode(1002, 1, 2, 900),
        ])

        _saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert deleted == []
        sonarr.del_episode_file.assert_not_called()
        sonarr.upd_episode_monitor.assert_not_called()

    def test_multi_episode_file_deleted_once_when_all_eligible(
        self, episode_cleaner
    ):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
            _plex_episode("plex://episode/e2", 502, 1, 2, "Second"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
            "502": _activity_entry(DAYS_AGO_30, title="Second", year=2024),
        })
        sonarr = _sonarr(
            [
                _sonarr_episode(1001, 1, 1, 900),
                _sonarr_episode(1002, 1, 2, 900),
            ],
            file_sizes={900: 500},
        )

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        # One file deletion, both episodes unmonitored, size counted once
        sonarr.del_episode_file.assert_called_once_with(900)
        # The shared file's size is fetched only once for both episodes
        sonarr.get_episode_file.assert_called_once_with(900)
        sonarr.upd_episode_monitor.assert_called_once_with([1001, 1002], False)
        assert saved == 500
        assert len(deleted) == 1
        # One manifest entry per episode, both pointing at the shared file
        entries = _manifest_calls(episode_cleaner)
        assert len(entries) == 2
        assert {e["episode_number"] for e in entries} == {1, 2}
        assert all(e["episode_file_id"] == 900 for e in entries)

    def test_file_delete_failure_no_unmonitor_no_count(self, episode_cleaner):
        from pyarr.exceptions import PyarrServerError

        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])
        sonarr.del_episode_file.side_effect = PyarrServerError("Server Error", {})

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert (saved, deleted) == (0, [])
        sonarr.upd_episode_monitor.assert_not_called()
        episode_cleaner.deletion_manifest.record.assert_not_called()

    def test_dry_run_records_manifest_and_changes_nothing_in_sonarr(
        self, episode_cleaner
    ):
        episode_cleaner.config.settings["dry_run"] = True
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr(
            [_sonarr_episode(1001, 1, 1, 900)], file_sizes={900: 111}
        )

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        sonarr.del_episode_file.assert_not_called()
        sonarr.upd_episode_monitor.assert_not_called()
        assert saved == 111
        assert len(deleted) == 1
        (entry,) = _manifest_calls(episode_cleaner)
        assert entry["media_type"] == "episode"
        assert entry["dry_run"] is True

    def test_protected_library_skipped_in_episode_mode(self, episode_cleaner):
        library = dict(EPISODE_LIBRARY, protected=True)
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        result = episode_cleaner.process_library(library, sonarr, [SONARR_SHOW])

        assert result == (0, [], [])
        sonarr.get_episode.assert_not_called()
        sonarr.del_episode_file.assert_not_called()

    def test_show_level_exclusion_excludes_its_episodes(self, episode_cleaner):
        library = dict(
            EPISODE_LIBRARY,
            exclude={"collections": ["Elijah's Shows"]},
        )
        plex_show = _plex_show(
            [_plex_episode("plex://episode/e1", 501, 1, 1, "Pilot")],
            collections=["Elijah's Shows"],
        )
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        _saved, deleted, _ = episode_cleaner.process_library(
            library, sonarr, [SONARR_SHOW]
        )

        assert deleted == []
        sonarr.get_episode.assert_not_called()
        sonarr.del_episode_file.assert_not_called()

    def test_max_actions_per_run_respected(self, episode_cleaner):
        library = dict(EPISODE_LIBRARY, max_actions_per_run=2)
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "One"),
            _plex_episode("plex://episode/e2", 502, 1, 2, "Two"),
            _plex_episode("plex://episode/e3", 503, 1, 3, "Three"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="One", year=2024),
            "502": _activity_entry(DAYS_AGO_30, title="Two", year=2024),
            "503": _activity_entry(DAYS_AGO_30, title="Three", year=2024),
        })
        sonarr = _sonarr([
            _sonarr_episode(1001, 1, 1, 900),
            _sonarr_episode(1002, 1, 2, 901),
            _sonarr_episode(1003, 1, 3, 902),
        ])

        _saved, deleted, preview = episode_cleaner.process_library(
            library, sonarr, [SONARR_SHOW]
        )

        assert sonarr.del_episode_file.call_count == 2
        assert len(deleted) == 2
        assert len(preview) == 1

    def test_oldest_watched_deleted_first(self, episode_cleaner):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "One"),
            _plex_episode("plex://episode/e2", 502, 1, 2, "Two"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(
                datetime.now() - timedelta(days=5), title="One", year=2024
            ),
            "502": _activity_entry(DAYS_AGO_30, title="Two", year=2024),
        })
        sonarr = _sonarr([
            _sonarr_episode(1001, 1, 1, 900),
            _sonarr_episode(1002, 1, 2, 901),
        ])

        episode_cleaner.process_library(EPISODE_LIBRARY, sonarr, [SONARR_SHOW])

        deleted_files = [
            call.args[0] for call in sonarr.del_episode_file.call_args_list
        ]
        assert deleted_files == [901, 900]

    def test_no_episode_activity_support_means_no_candidates(
        self, episode_cleaner
    ):
        """A watch provider without per-episode activity (e.g. Tautulli)
        must fail safe: episode mode deletes nothing."""
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        plex_library = MagicMock(key=2, totalSize=1)
        plex_library.all.return_value = [plex_show]
        episode_cleaner.get_plex_library = MagicMock(return_value=plex_library)
        provider = MagicMock(spec=["get_activity"])
        provider.get_activity.return_value = {
            "100": _activity_entry(DAYS_AGO_30),
        }
        episode_cleaner.watch_provider = provider
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])

        _saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        assert deleted == []
        sonarr.del_episode_file.assert_not_called()

    def test_free_up_never_gathers_whole_shows_for_episode_library(
        self, episode_cleaner
    ):
        """--free-up uses get_ordered_candidates; an episode-mode library
        must not yield whole-show candidates there."""
        episode_cleaner.get_plex_library = MagicMock(
            side_effect=AssertionError("episode library touched Plex for shows")
        )

        assert episode_cleaner.get_ordered_candidates(
            EPISODE_LIBRARY, MagicMock(), "show"
        ) == []


class TestEpisodeFileSizeRealApiShape:
    """Regression tests for the real Sonarr API shape.

    BJ's first real episode-mode dry run reported every candidate as
    "0 B": the code read the size from an embedded ``episodeFile``
    object on the episode, which Sonarr's API never sends - an episode
    carries only ``episodeFileId``, and the size lives on the separate
    episodeFile resource. These tests pin the real shape end to end.
    """

    def _cleaner_with_watched_episode(self, episode_cleaner):
        plex_show = _plex_show([
            _plex_episode("plex://episode/e1", 501, 1, 1, "Pilot"),
        ])
        _wire_cleaner(episode_cleaner, plex_show, {
            "501": _activity_entry(DAYS_AGO_30, title="Pilot", year=2024),
        })
        return episode_cleaner

    def test_episode_fixtures_match_real_api_shape(self):
        episode = _sonarr_episode(1001, 1, 1, 900)
        assert "episodeFile" not in episode
        assert episode["episodeFileId"] == 900

    def test_preview_line_carries_episode_file_size(self, episode_cleaner):
        """The dry-run preview line is formatted from the candidate's
        size, which must be the episodeFile resource's size."""
        episode_cleaner.config.settings["dry_run"] = True
        self._cleaner_with_watched_episode(episode_cleaner)
        sonarr = _sonarr(
            [_sonarr_episode(1001, 1, 1, 900)], file_sizes={900: 123_456_789}
        )

        with patch("app.media_cleaner.logger") as mock_logger:
            saved, deleted, _ = episode_cleaner.process_library(
                EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
            )

        assert saved == 123_456_789
        assert deleted[0]["statistics"]["sizeOnDisk"] == 123_456_789
        deletion_logs = mock_logger.log_deletion.call_args_list
        assert len(deletion_logs) == 1
        assert deletion_logs[0].kwargs["size_bytes"] == 123_456_789
        assert deletion_logs[0].kwargs["extra_info"] == "S01E01"
        (entry,) = _manifest_calls(episode_cleaner)
        assert entry["size_bytes"] == 123_456_789

    def test_episode_file_lookup_failure_degrades_to_zero(
        self, episode_cleaner
    ):
        """A failing episodeFile lookup must not break the run: the
        episode is still deleted, its size just counts as 0."""
        self._cleaner_with_watched_episode(episode_cleaner)
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)])
        sonarr.get_episode_file.side_effect = RuntimeError("Sonarr down")

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        sonarr.del_episode_file.assert_called_once_with(900)
        sonarr.upd_episode_monitor.assert_called_once_with([1001], False)
        assert saved == 0
        assert len(deleted) == 1
        (entry,) = _manifest_calls(episode_cleaner)
        assert entry["size_bytes"] == 0

    def test_episode_file_without_size_degrades_to_zero(
        self, episode_cleaner
    ):
        """An episodeFile resource with no size field counts as 0."""
        self._cleaner_with_watched_episode(episode_cleaner)
        sonarr = _sonarr([_sonarr_episode(1001, 1, 1, 900)], file_sizes={})

        saved, deleted, _ = episode_cleaner.process_library(
            EPISODE_LIBRARY, sonarr, [SONARR_SHOW]
        )

        sonarr.del_episode_file.assert_called_once_with(900)
        assert saved == 0
        assert len(deleted) == 1


# ---------------------------------------------------------------------------
# Deleterr level: run accounting and the Leaving Soon bypass
# ---------------------------------------------------------------------------

def _build_sonarr_deleterr(tmp_path, cleaner, sonarr_instance, libraries):
    import json  # noqa: F401  (kept local to mirror test_last_run_status)

    from app.deleterr import Deleterr
    from app.state import StateManager

    config = MagicMock()
    config.settings = {
        "dry_run": False,
        "plex": {"url": "http://plex", "token": "t"},
        "radarr": [],
        "sonarr": [{"name": "Sonarr", "url": "http://sonarr", "api_key": "k"}],
        "libraries": libraries,
    }
    state_manager = StateManager(str(tmp_path / ".deleterr_state.json"))
    with patch("app.deleterr.MediaCleaner", return_value=cleaner), \
         patch("app.deleterr.PlexMediaServer", return_value=MagicMock()), \
         patch("app.deleterr.StateManager", side_effect=lambda: state_manager), \
         patch("app.deleterr.DRadarr", return_value=MagicMock()), \
         patch("app.deleterr.DSonarr", return_value=sonarr_instance):
        return Deleterr(config)


def _episode_deleted_item(label="S01E01", size=111):
    return {
        "title": f"Test Show ({label})",
        "year": 2019,
        "statistics": {"sizeOnDisk": size},
    }


class TestDeleterrEpisodeMode:
    def test_last_run_counts_episode_deletions(self, tmp_path):
        import json

        cleaner = MagicMock()
        cleaner.process_library.return_value = (
            222,
            [_episode_deleted_item("S01E01"), _episode_deleted_item("S01E02")],
            [],
        )
        sonarr = MagicMock()
        sonarr.get_series.return_value = [SONARR_SHOW]

        _build_sonarr_deleterr(tmp_path, cleaner, sonarr, [EPISODE_LIBRARY])

        status = json.loads((tmp_path / "last_run.json").read_text())
        assert status["outcome"] == "success"
        (library,) = status["libraries"]
        assert library["status"] == "processed"
        assert library["deleted"] == 2
        assert status["totals"]["deleted"] == 2

    def test_leaving_soon_is_bypassed_in_episode_mode(self, tmp_path):
        """Leaving Soon tags whole shows; episode mode must run the
        normal episode flow instead of the death-row pattern."""
        from app.deleterr import Deleterr

        library = dict(
            EPISODE_LIBRARY,
            leaving_soon={"collection": {"name": "Leaving Soon"}},
        )
        cleaner = MagicMock()
        cleaner.process_library.return_value = (0, [], [])
        sonarr = MagicMock()
        sonarr.get_series.return_value = [SONARR_SHOW]

        with patch.object(
            Deleterr, "_process_death_row",
            side_effect=AssertionError("death row used in episode mode"),
        ):
            _build_sonarr_deleterr(tmp_path, cleaner, sonarr, [library])

        cleaner.process_library.assert_called_once()
