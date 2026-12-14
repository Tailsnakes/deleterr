"""Every deletion lands in the deletion manifest (the re-add list).

Entries are JSON Lines alongside the state file. Real deletions and
dry-run simulations are both recorded; dry-run entries are marked
"dry_run": true. A manifest write failure must never break a run.
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.manifest import DeletionManifest
from app.media_cleaner import MediaCleaner

SHOW_LIBRARY = {"name": "TV Shows", "sonarr": "Sonarr", "action_mode": "delete"}
MOVIE_LIBRARY = {"name": "Movies", "radarr": "Radarr", "action_mode": "delete"}

SHOW = {
    "id": 42, "title": "Example Show", "year": 2021, "tvdbId": 12345,
    "imdbId": "tt1234567",
    "statistics": {"sizeOnDisk": 5000, "episodeFileCount": 12},
}
MOVIE = {
    "id": 7, "title": "Example Movie", "year": 2001, "tmdbId": 999,
    "imdbId": "tt7654321", "sizeOnDisk": 2000,
}


def _read_entries(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.fixture
def cleaner(tmp_path):
    config = MagicMock(settings={
        "plex": {"url": "http://plex", "token": "t"},
        "dry_run": False,
    })
    with patch("app.modules.plex_watch_provider.PlexServer"), \
         patch("app.media_cleaner.PlexServer"):
        media_cleaner = MediaCleaner(config)
    media_cleaner.deletion_manifest = DeletionManifest(
        str(tmp_path / "manifest.jsonl")
    )
    return media_cleaner


class TestManifestWriter:
    def test_record_writes_json_line_with_re_add_fields(self, tmp_path):
        path = tmp_path / "manifest.jsonl"
        manifest = DeletionManifest(str(path))

        assert manifest.record(
            library_name="TV Shows", media_type="show", title="Example Show",
            year=2021, arr_id=42, instance_name="Sonarr",
            plex_rating_key=555, size_bytes=5000, dry_run=False,
            tvdb_id=12345, imdb_id="tt1234567",
        ) is True

        (entry,) = _read_entries(path)
        assert entry["library"] == "TV Shows"
        assert entry["media_type"] == "show"
        assert entry["title"] == "Example Show"
        assert entry["year"] == 2021
        assert entry["arr_id"] == 42
        assert entry["instance"] == "Sonarr"
        assert entry["plex_rating_key"] == "555"
        assert entry["tvdb_id"] == 12345
        assert entry["imdb_id"] == "tt1234567"
        assert entry["size_bytes"] == 5000
        assert entry["dry_run"] is False
        assert entry["timestamp"]

    def test_record_appends(self, tmp_path):
        path = tmp_path / "manifest.jsonl"
        manifest = DeletionManifest(str(path))
        manifest.record(library_name="Movies", media_type="movie", title="One")
        manifest.record(library_name="Movies", media_type="movie", title="Two")
        assert [e["title"] for e in _read_entries(path)] == ["One", "Two"]

    def test_record_failure_returns_false_instead_of_raising(self, tmp_path):
        # Parent path is a regular file: opening the manifest must fail.
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory")
        manifest = DeletionManifest(str(blocker / "manifest.jsonl"))
        assert manifest.record(
            library_name="Movies", media_type="movie", title="Movie"
        ) is False


class TestMediaCleanerManifestHooks:
    def test_confirmed_show_deletion_is_recorded(self, cleaner, tmp_path):
        cleaner.delete_series = MagicMock(return_value=True)

        assert cleaner.delete_show_if_allowed(SHOW_LIBRARY, MagicMock(), SHOW) is True

        (entry,) = _read_entries(tmp_path / "manifest.jsonl")
        assert entry["title"] == "Example Show"
        assert entry["arr_id"] == 42
        assert entry["size_bytes"] == 5000
        assert entry["dry_run"] is False

    def test_skipped_show_deletion_is_not_recorded(self, cleaner, tmp_path):
        cleaner.delete_series = MagicMock(return_value=False)

        assert cleaner.delete_show_if_allowed(SHOW_LIBRARY, MagicMock(), SHOW) is False

        assert not (tmp_path / "manifest.jsonl").exists()

    def test_confirmed_movie_deletion_is_recorded(self, cleaner, tmp_path):
        radarr = MagicMock()
        cleaner.delete_movie_if_allowed(MOVIE_LIBRARY, radarr, MOVIE)

        radarr.del_movie.assert_called_once()
        (entry,) = _read_entries(tmp_path / "manifest.jsonl")
        assert entry["title"] == "Example Movie"
        assert entry["arr_id"] == 7
        assert entry["tmdb_id"] == 999
        assert entry["size_bytes"] == 2000
        assert entry["dry_run"] is False

    def test_dry_run_show_is_recorded_as_simulation(self, cleaner, tmp_path):
        cleaner.config.settings["dry_run"] = True
        cleaner.delete_show_if_allowed = MagicMock()

        cleaner.process_show(SHOW_LIBRARY, MagicMock(), SHOW, 0, 10)

        cleaner.delete_show_if_allowed.assert_not_called()
        (entry,) = _read_entries(tmp_path / "manifest.jsonl")
        assert entry["title"] == "Example Show"
        assert entry["dry_run"] is True

    def test_dry_run_movie_is_recorded_as_simulation(self, cleaner, tmp_path):
        cleaner.config.settings["dry_run"] = True
        cleaner.delete_movie_if_allowed = MagicMock()

        cleaner.process_movie(MOVIE_LIBRARY, MagicMock(), MOVIE, 0, 10)

        cleaner.delete_movie_if_allowed.assert_not_called()
        (entry,) = _read_entries(tmp_path / "manifest.jsonl")
        assert entry["title"] == "Example Movie"
        assert entry["dry_run"] is True

    def test_manifest_failure_does_not_break_deletion(self, cleaner, tmp_path):
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory")
        cleaner.deletion_manifest = DeletionManifest(str(blocker / "m.jsonl"))
        cleaner.delete_series = MagicMock(return_value=True)

        # Must not raise even though the manifest cannot be written.
        assert cleaner.delete_show_if_allowed(SHOW_LIBRARY, MagicMock(), SHOW) is True


class TestDeathRowManifestHook:
    """The leaving_soon (death row) flow deletes via Deleterr directly;
    those deletions must reach the manifest too, with the Plex rating key."""

    def _make_deleterr(self, dry_run):
        from app.deleterr import Deleterr

        config = MagicMock()
        config.settings = {
            "dry_run": dry_run,
            "plex": {"url": "http://plex", "token": "t"},
            "sonarr": [],
            "radarr": [],
            "libraries": [],
        }
        with patch("app.deleterr.MediaCleaner", return_value=MagicMock()), \
             patch("app.deleterr.PlexMediaServer", return_value=MagicMock()), \
             patch("app.deleterr.StateManager", return_value=MagicMock()):
            return Deleterr(config)

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_death_row_deletion_is_recorded(self, dry_run):
        deleterr = self._make_deleterr(dry_run)
        library = {"name": "Movies", "radarr": "Radarr"}
        media_item = dict(MOVIE)
        plex_item = MagicMock(ratingKey=555, title="Example Movie")

        deleterr.media_server.get_library = MagicMock(return_value=MagicMock())
        deleterr.media_server.find_item = MagicMock(return_value=plex_item)
        deleterr._get_death_row_items = MagicMock(return_value=[plex_item])
        deleterr._get_universe_ids = MagicMock(
            return_value={"tmdb": set(), "tvdb": set(), "imdb": set(), "scanned": 1}
        )
        deleterr._get_deletion_candidates = MagicMock(return_value=[media_item])
        radarr = MagicMock()

        with patch(
            "app.media_cleaner.library_meets_disk_space_threshold",
            return_value=True,
        ):
            _, deleted, *_ = deleterr._process_death_row(library, radarr, "movie")

        assert deleted == [media_item]
        if dry_run:
            radarr.del_movie.assert_not_called()
        else:
            radarr.del_movie.assert_called_once()
        deleterr.media_cleaner._record_deletion.assert_called_once_with(
            library, "movie", media_item, dry_run, plex_rating_key=555
        )
