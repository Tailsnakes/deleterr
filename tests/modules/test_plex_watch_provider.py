import pytest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from app.modules.plex_watch_provider import PlexWatchProvider
from app.modules.watch_provider import WatchDataProvider


@pytest.fixture
def mock_plex_server():
    with patch("app.modules.plex_watch_provider.PlexServer") as mock_cls:
        mock_server = MagicMock()
        mock_cls.return_value = mock_server
        yield mock_server


@pytest.fixture
def provider(mock_plex_server):
    return PlexWatchProvider("http://localhost:32400", "test_token")


class TestPlexWatchProviderProtocol:
    def test_plex_satisfies_protocol(self, provider):
        """PlexWatchProvider instance is recognized as a WatchDataProvider."""
        assert isinstance(provider, WatchDataProvider)


class TestTestConnection:
    def test_test_connection(self, provider, mock_plex_server):
        """test_connection calls plex.library.sections()."""
        provider.test_connection()
        mock_plex_server.library.sections.assert_called_once()


class TestRefreshLibrary:
    def test_refresh_library(self, provider, mock_plex_server):
        """refresh_library calls sectionByID().refresh()."""
        provider.refresh_library("1")
        mock_plex_server.library.sectionByID.assert_called_once_with(1)
        mock_plex_server.library.sectionByID.return_value.refresh.assert_called_once()


class TestGetActivity:
    def _make_movie_item(self, guid, rating_key, title, year, viewed_at):
        item = MagicMock()
        item.type = "movie"
        item.guid = guid
        item.ratingKey = rating_key
        item.title = title
        item.year = year
        item.viewedAt = viewed_at
        return item

    def _make_episode_item(
        self, guid, grandparent_rating_key, grandparent_title, year, viewed_at
    ):
        item = MagicMock()
        item.type = "episode"
        item.guid = guid
        item.grandparentRatingKey = grandparent_rating_key
        item.grandparentTitle = grandparent_title
        item.grandparentYear = year
        item.year = year
        item.viewedAt = viewed_at
        return item

    def test_get_activity_movies(self, provider, mock_plex_server):
        """Movie history is keyed by GUID and ratingKey."""
        viewed = datetime(2024, 6, 15, 12, 0, 0)
        movie = self._make_movie_item(
            "plex://movie/abc", 100, "Test Movie", 2020, viewed
        )
        mock_plex_server.history.return_value = [movie]

        result = provider.get_activity("1")

        assert "plex://movie/abc" in result
        assert "100" in result
        assert result["plex://movie/abc"]["title"] == "Test Movie"
        assert result["plex://movie/abc"]["year"] == 2020

    def test_get_activity_tv_shows(self, provider, mock_plex_server):
        """Episode history is keyed by GUID and grandparentRatingKey."""
        viewed = datetime(2024, 6, 15, 12, 0, 0)
        episode = self._make_episode_item(
            "plex://episode/xyz", 200, "Test Show", 2019, viewed
        )
        mock_plex_server.history.return_value = [episode]

        result = provider.get_activity("1")

        assert "plex://episode/xyz" in result
        assert "200" in result
        assert result["200"]["title"] == "Test Show"
        assert result["200"]["year"] == 2019

    def test_get_activity_keeps_most_recent(self, provider, mock_plex_server):
        """When the same key appears multiple times, keep the most recent."""
        older = datetime(2024, 1, 1, 0, 0, 0)
        newer = datetime(2024, 6, 15, 12, 0, 0)

        movie_old = self._make_movie_item(
            "plex://movie/abc", 100, "Test Movie", 2020, older
        )
        movie_new = self._make_movie_item(
            "plex://movie/abc", 100, "Test Movie", 2020, newer
        )
        mock_plex_server.history.return_value = [movie_old, movie_new]

        result = provider.get_activity("1")

        assert result["plex://movie/abc"]["last_watched"] == newer

    def test_get_activity_empty(self, provider, mock_plex_server):
        """Empty history returns empty dict."""
        mock_plex_server.history.return_value = []

        result = provider.get_activity("1")

        assert result == {}


class TestHasUserWatched:
    def _setup_accounts(self, mock_plex_server, accounts):
        """Set up mock system accounts."""
        mock_accounts = []
        for name, account_id in accounts:
            account = MagicMock()
            account.name = name
            account.id = account_id
            mock_accounts.append(account)
        mock_plex_server.systemAccounts.return_value = mock_accounts

    def test_has_user_watched_found(self, provider, mock_plex_server):
        """Returns True when user has watched the item."""
        self._setup_accounts(mock_plex_server, [("testuser", 42)])
        mock_plex_server.history.return_value = [MagicMock()]

        result = provider.has_user_watched("1", "100", None, "testuser")

        assert result is True
        mock_plex_server.history.assert_called_once_with(
            librarySectionID=1,
            ratingKey=100,
            accountID=42,
            maxresults=1,
        )

    def test_has_user_watched_not_found(self, provider, mock_plex_server):
        """Returns False when user has not watched the item."""
        self._setup_accounts(mock_plex_server, [("testuser", 42)])
        mock_plex_server.history.return_value = []

        result = provider.has_user_watched("1", "100", None, "testuser")

        assert result is False

    def test_has_user_watched_unknown_user(self, provider, mock_plex_server):
        """Returns False for unknown username."""
        self._setup_accounts(mock_plex_server, [("otheruser", 99)])

        result = provider.has_user_watched("1", "100", None, "unknown_user")

        assert result is False

    def test_has_user_watched_uses_grandparent_key(self, provider, mock_plex_server):
        """Uses grandparent_rating_key for TV shows."""
        self._setup_accounts(mock_plex_server, [("testuser", 42)])
        mock_plex_server.history.return_value = [MagicMock()]

        provider.has_user_watched("1", "100", "200", "testuser")

        mock_plex_server.history.assert_called_once_with(
            librarySectionID=1,
            ratingKey=200,
            accountID=42,
            maxresults=1,
        )

    def test_has_user_watched_empty_user(self, provider, mock_plex_server):
        """Returns False for empty user string."""
        result = provider.has_user_watched("1", "100", None, "")
        assert result is False

    def test_has_user_watched_no_key(self, provider, mock_plex_server):
        """Returns False when both rating_key and grandparent_rating_key are None."""
        result = provider.has_user_watched("1", None, None, "testuser")
        assert result is False


def _episode_history(**attrs):
    """Build a real plexapi EpisodeHistory as returned by PlexServer.history().

    Plex's history endpoint omits grandparentRatingKey and guid for episodes;
    only grandparentKey (/library/metadata/<id>) identifies the show (#317).
    """
    from xml.etree import ElementTree as ET
    from plexapi.video import EpisodeHistory

    base = {
        "historyKey": "/status/sessions/history/1",
        "key": "/library/metadata/200",
        "parentKey": "/library/metadata/150",
        "grandparentKey": "/library/metadata/100",
        "title": "Pilot",
        "grandparentTitle": "Modern Family",
        "type": "episode",
        "viewedAt": "1759500000",
        "accountID": "1",
        "librarySectionID": "2",
    }
    base.update(attrs)
    element = ET.Element("Video", {k: v for k, v in base.items() if v is not None})
    return EpisodeHistory(MagicMock(), element, initpath="/status/sessions/history/all")


class TestEpisodeHistoryShowIdentity:
    """Episode plays must map back to their show (#317)."""

    def test_fixture_matches_plex_history_shape(self):
        entry = _episode_history()
        assert entry.grandparentRatingKey is None
        assert entry.guid is None

    def test_show_key_derived_from_grandparent_key(self, provider, mock_plex_server):
        mock_plex_server.history.return_value = [_episode_history()]

        result = provider.get_activity("2")

        assert "100" in result
        assert result["100"]["title"] == "Modern Family"
        assert result["100"]["last_watched"] == datetime.fromtimestamp(1759500000)

    def test_grandparent_guid_used_when_present(self, provider, mock_plex_server):
        mock_plex_server.history.return_value = [
            _episode_history(grandparentGuid="plex://show/abc")
        ]

        result = provider.get_activity("2")

        assert "plex://show/abc" in result
        assert "100" in result

    def test_most_recent_play_per_show(self, provider, mock_plex_server):
        mock_plex_server.history.return_value = [
            _episode_history(viewedAt="1700000000"),
            _episode_history(key="/library/metadata/201", viewedAt="1759500000"),
        ]

        result = provider.get_activity("2")

        assert result["100"]["last_watched"] == datetime.fromtimestamp(1759500000)

    def test_unresolvable_show_warns_and_continues(
        self, provider, mock_plex_server, caplog
    ):
        """Fork behaviour (replaces upstream's fail-safe raise): plays that
        can't be tied to a show are ignored with a warning naming the show,
        and resolvable plays are still returned. Upstream raised
        PlexWatchHistoryError here, which skipped the whole library; on
        servers where most Plex history lacks show attribution that made
        the direct-Plex provider unusable.
        """
        import logging

        from app.modules.plex_watch_provider import PlexWatchHistoryError
        from app.modules.tautulli import TautulliApiError

        mock_plex_server.history.return_value = [
            _episode_history(),
            _episode_history(
                grandparentKey=None,
                grandparentTitle="Ghost Show",
                viewedAt="1759600000",
            ),
        ]

        with caplog.at_level(logging.WARNING, logger="deleterr"):
            result = provider.get_activity("2")

        # The resolvable play is still returned
        assert "100" in result
        assert result["100"]["title"] == "Modern Family"
        # The unresolvable play is ignored, with a warning naming its show
        assert "Ghost Show" in caplog.text
        assert "being IGNORED" in caplog.text
        # The error type still exists for the per-library handlers that
        # reference it (scheduled run and --free-up)
        assert issubclass(PlexWatchHistoryError, TautulliApiError)

    def test_unresolvable_warning_names_every_show(
        self, provider, mock_plex_server, caplog
    ):
        """The warning lists ALL unresolvable shows (upstream truncated to 5),
        so the list can be checked against the library before trusting the
        watched/unwatched verdicts."""
        import logging

        mock_plex_server.history.return_value = [
            _episode_history(
                grandparentKey=None,
                grandparentTitle=f"Ghost Show {i}",
                viewedAt="1759600000",
            )
            for i in range(7)
        ]

        with caplog.at_level(logging.WARNING, logger="deleterr"):
            result = provider.get_activity("2")

        assert result == {}
        for i in range(7):
            assert f"Ghost Show {i}" in caplog.text

    def test_recently_watched_show_matches_plex_show(self, provider, mock_plex_server):
        from app.media_cleaner import find_watched_data

        mock_plex_server.history.return_value = [_episode_history()]
        show = MagicMock(guid="plex://show/abc", ratingKey=100, title="Modern Family", year=2009)

        watched = find_watched_data(show, provider.get_activity("2"))

        assert watched is not None
        assert watched["last_watched"] == datetime.fromtimestamp(1759500000)


class TestPlexProviderShowHistoryOnDemand:
    """--free-up (get_ordered_candidates) must see Plex episode plays (#317)."""

    def _cleaner(self, history):
        from app.modules.plex_watch_provider import PlexWatchProvider

        from app.media_cleaner import MediaCleaner

        with patch("app.modules.plex_watch_provider.PlexServer") as server_cls, \
                patch("app.media_cleaner.PlexServer"):
            server_cls.return_value.history.return_value = history
            cleaner = MediaCleaner(MagicMock(settings={"plex": {"url": "http://plex", "token": "t"}}))
            cleaner.watch_provider = PlexWatchProvider("http://plex", "token")
        return cleaner

    def test_recently_watched_show_is_not_a_candidate(self):
        recent = str(int((datetime.now() - timedelta(days=8)).timestamp()))
        cleaner = self._cleaner([_episode_history(viewedAt=recent)])

        show = MagicMock(
            guid="plex://show/abc", guids=[], ratingKey=100,
            title="Modern Family", year=2009, collections=[],
            addedAt=datetime(2015, 1, 1),
        )
        plex_library = MagicMock(key=2, totalSize=1)
        plex_library.all.return_value = [show]
        cleaner.get_plex_library = MagicMock(return_value=plex_library)
        sonarr_show = {
            "title": "Modern Family", "year": 2009, "alternateTitles": [],
            "tvdbId": 95011, "seriesType": "standard", "path": "/tv/Modern Family",
            "statistics": {"episodeFileCount": 250, "sizeOnDisk": 1},
        }
        library = {"name": "TV", "sonarr": "Sonarr", "last_watched_threshold": 365}

        candidates = cleaner.get_ordered_candidates(
            library, MagicMock(), "show", all_data=[sonarr_show]
        )

        assert candidates == []
def _view_state_movie(guid, rating_key, title, year, view_count, last_viewed_at):
    """A library movie item carrying Plex view state (no history needed)."""
    item = MagicMock()
    item.type = "movie"
    item.guid = guid
    item.ratingKey = rating_key
    item.title = title
    item.year = year
    item.viewCount = view_count
    item.lastViewedAt = last_viewed_at
    return item


def _view_state_episode(view_count, last_viewed_at):
    item = MagicMock()
    item.type = "episode"
    item.viewCount = view_count
    item.lastViewedAt = last_viewed_at
    return item


def _view_state_show(guid, rating_key, title, year, episodes):
    """A library show item; its view state lives on its episodes."""
    item = MagicMock()
    item.type = "show"
    item.guid = guid
    item.ratingKey = rating_key
    item.title = title
    item.year = year
    item.viewCount = 0
    item.lastViewedAt = None
    item.episodes.return_value = episodes
    return item


class TestGetActivityViewState:
    """Watch state derived from the library items themselves.

    On servers where Plex's history feed omits the show links for episode
    plays, history alone makes actively watched shows look unwatched. The
    items' own view state (viewCount/lastViewedAt) is recorded on the
    items and cannot lose that link, so it is merged into the activity.
    """

    def test_show_watched_via_episode_view_state_without_history_links(
        self, provider, mock_plex_server
    ):
        """A show whose history plays are all unresolvable is still
        reported watched, from its episodes' view state."""
        watched_at = datetime(2024, 6, 15, 12, 0, 0)
        show = _view_state_show(
            "plex://show/abc", 100, "Paw Patrol", 2013,
            episodes=[
                _view_state_episode(0, None),
                _view_state_episode(3, watched_at),
            ],
        )
        # History has a play for the show but with no usable show link.
        orphan = MagicMock()
        orphan.type = "episode"
        orphan.viewedAt = watched_at
        orphan.grandparentTitle = "Paw Patrol"
        orphan.grandparentYear = 2013
        orphan.guid = None
        orphan.grandparentGuid = None
        orphan.grandparentRatingKey = None
        orphan.grandparentKey = None
        mock_plex_server.history.return_value = [orphan]

        result = provider.get_activity("2", library_items=[show])

        assert result["100"]["last_watched"] == watched_at
        assert result["plex://show/abc"]["title"] == "Paw Patrol"

    def test_show_last_watched_is_newest_episode(self, provider, mock_plex_server):
        older = datetime(2024, 1, 1, 0, 0, 0)
        newer = datetime(2024, 6, 15, 12, 0, 0)
        show = _view_state_show(
            "plex://show/abc", 100, "Test Show", 2019,
            episodes=[
                _view_state_episode(1, newer),
                _view_state_episode(2, older),
            ],
        )
        mock_plex_server.history.return_value = []

        result = provider.get_activity("2", library_items=[show])

        assert result["100"]["last_watched"] == newer

    def test_never_watched_show_not_reported_watched(
        self, provider, mock_plex_server
    ):
        show = _view_state_show(
            "plex://show/abc", 100, "Unwatched Show", 2019,
            episodes=[_view_state_episode(0, None), _view_state_episode(0, None)],
        )
        mock_plex_server.history.return_value = []

        result = provider.get_activity("2", library_items=[show])

        assert result == {}

    def test_movie_watched_via_view_state(self, provider, mock_plex_server):
        watched_at = datetime(2024, 6, 15, 12, 0, 0)
        movie = _view_state_movie(
            "plex://movie/abc", 300, "Test Movie", 2020, 2, watched_at
        )
        mock_plex_server.history.return_value = []

        result = provider.get_activity("1", library_items=[movie])

        assert result["300"]["last_watched"] == watched_at
        assert result["plex://movie/abc"]["title"] == "Test Movie"

    def test_movie_never_watched_not_reported(self, provider, mock_plex_server):
        movie = _view_state_movie(
            "plex://movie/abc", 300, "Test Movie", 2020, 0, None
        )
        mock_plex_server.history.return_value = []

        result = provider.get_activity("1", library_items=[movie])

        assert result == {}

    def test_view_state_and_history_keep_newest(self, provider, mock_plex_server):
        """A newer history play wins over an older view-state timestamp
        and vice versa - the sources are merged, not prioritized."""
        older = datetime(2024, 1, 1, 0, 0, 0)
        newer = datetime(2024, 6, 15, 12, 0, 0)

        history_movie = MagicMock()
        history_movie.type = "movie"
        history_movie.guid = "plex://movie/abc"
        history_movie.ratingKey = 300
        history_movie.title = "Test Movie"
        history_movie.year = 2020
        history_movie.viewedAt = newer
        mock_plex_server.history.return_value = [history_movie]
        movie = _view_state_movie(
            "plex://movie/abc", 300, "Test Movie", 2020, 1, older
        )

        result = provider.get_activity("1", library_items=[movie])

        assert result["300"]["last_watched"] == newer

    def test_show_episodes_failure_falls_back_to_history(
        self, provider, mock_plex_server
    ):
        """If a show's episodes cannot be listed, view state is skipped
        for it and history-derived activity is still returned."""
        show = _view_state_show(
            "plex://show/abc", 100, "Modern Family", 2009, episodes=[]
        )
        show.episodes.side_effect = RuntimeError("not connected")
        mock_plex_server.history.return_value = [_episode_history()]

        result = provider.get_activity("2", library_items=[show])

        assert result["100"]["title"] == "Modern Family"


class TestGetActivityHistoryWindow:
    """history_since bounds the Plex history fetch via mindate (Task: speed).

    Plays older than the window cannot change any decision for the
    library, so they are not fetched. Without a window the fetch is
    exactly as before (unbounded).
    """

    def _make_movie_item(self, guid, rating_key, title, year, viewed_at):
        item = MagicMock()
        item.type = "movie"
        item.guid = guid
        item.ratingKey = rating_key
        item.title = title
        item.year = year
        item.viewedAt = viewed_at
        return item

    def test_history_window_is_passed_as_mindate(self, provider, mock_plex_server):
        since = datetime(2025, 1, 1, 12, 0, 0)
        mock_plex_server.history.return_value = []

        provider.get_activity("1", history_since=since)

        mock_plex_server.history.assert_called_once_with(
            librarySectionID=1, maxresults=100000, mindate=since
        )

    def test_no_window_keeps_unbounded_fetch(self, provider, mock_plex_server):
        mock_plex_server.history.return_value = []

        provider.get_activity("1")

        mock_plex_server.history.assert_called_once_with(
            librarySectionID=1, maxresults=100000
        )

    def test_windowed_result_matches_unbounded_for_recent_plays(
        self, provider, mock_plex_server
    ):
        viewed = datetime.now() - timedelta(days=2)
        movie = self._make_movie_item(
            "plex://movie/abc", 100, "Test Movie", 2020, viewed
        )
        mock_plex_server.history.return_value = [movie]
        since = datetime.now() - timedelta(days=31)

        windowed = provider.get_activity("1", history_since=since)
        unbounded = provider.get_activity("1")

        assert windowed == unbounded
        assert windowed["plex://movie/abc"]["last_watched"] == viewed


class TestParallelViewStateWalk:
    """The view-state merge fans out over a thread pool (Task: speed).

    Results must be identical to the sequential walk: newest episode
    lastViewedAt wins per show, and one show whose episodes cannot be
    listed contributes nothing without breaking the others.
    """

    def _shows(self):
        t1 = datetime(2024, 3, 1, 20, 0, 0)
        t2 = datetime(2024, 6, 15, 12, 0, 0)
        t3 = datetime(2024, 9, 2, 8, 30, 0)
        shows = [
            _view_state_show(
                "plex://show/a", 101, "Alpha", 2018,
                episodes=[
                    _view_state_episode(1, t1),
                    _view_state_episode(2, t2),
                ],
            ),
            _view_state_show(
                "plex://show/b", 102, "Beta", 2020,
                episodes=[_view_state_episode(0, None)],
            ),
            _view_state_show(
                "plex://show/c", 103, "Gamma", 2021,
                episodes=[_view_state_episode(4, t3)],
            ),
        ]
        return shows, t2, t3

    def test_multi_show_results_match_sequential_expectation(
        self, provider, mock_plex_server
    ):
        shows, newest_alpha, gamma_time = self._shows()
        mock_plex_server.history.return_value = []

        result = provider.get_activity("2", library_items=shows)

        assert result["101"]["last_watched"] == newest_alpha
        assert result["plex://show/a"]["last_watched"] == newest_alpha
        assert result["103"]["last_watched"] == gamma_time
        assert result["plex://show/c"]["title"] == "Gamma"
        # The never-watched show contributes nothing.
        assert "102" not in result
        assert "plex://show/b" not in result
        assert len(result) == 4

    def test_results_are_deterministic_across_runs(
        self, provider, mock_plex_server
    ):
        shows, _, _ = self._shows()
        mock_plex_server.history.return_value = []

        first = provider.get_activity("2", library_items=shows)
        second = provider.get_activity("2", library_items=shows)

        assert first == second

    def test_one_failing_show_does_not_break_others(
        self, provider, mock_plex_server
    ):
        shows, newest_alpha, gamma_time = self._shows()
        broken = _view_state_show(
            "plex://show/broken", 199, "Broken", 2022, episodes=[]
        )
        broken.episodes.side_effect = RuntimeError("Plex unreachable")
        mock_plex_server.history.return_value = []

        result = provider.get_activity(
            "2", library_items=[shows[0], broken, shows[2]]
        )

        assert result["101"]["last_watched"] == newest_alpha
        assert result["103"]["last_watched"] == gamma_time
        assert "199" not in result
        assert "plex://show/broken" not in result


def _episode_with_identity(guid, rating_key, title, view_count, last_viewed_at):
    """A library episode item with identity + view state."""
    item = MagicMock()
    item.type = "episode"
    item.guid = guid
    item.ratingKey = rating_key
    item.title = title
    item.year = 2024
    item.viewCount = view_count
    item.lastViewedAt = last_viewed_at
    return item


def _history_episode(guid, rating_key, title, viewed_at, show_rating_key=200):
    """A history entry for an episode play (carries the EPISODE's own
    guid/ratingKey, plus the show links get_activity uses)."""
    item = MagicMock()
    item.type = "episode"
    item.guid = guid
    item.ratingKey = rating_key
    item.title = title
    item.year = 2024
    item.viewedAt = viewed_at
    item.grandparentTitle = "Test Show"
    item.grandparentYear = 2019
    item.grandparentGuid = "plex://show/abc"
    item.grandparentRatingKey = show_rating_key
    item.grandparentKey = f"/library/metadata/{show_rating_key}"
    return item


class TestGetEpisodeActivity:
    """Per-episode activity for episode mode: keyed by the EPISODE's own
    GUID and rating key (never the show's), merged from view state and
    history with newest-wins, exactly like get_activity."""

    def test_episode_activity_from_view_state(self, provider, mock_plex_server):
        watched_at = datetime(2024, 6, 15, 12, 0, 0)
        show = _view_state_show(
            "plex://show/abc", 100, "Test Show", 2019,
            episodes=[
                _episode_with_identity("plex://episode/e1", 501, "Pilot", 2, watched_at),
                _episode_with_identity("plex://episode/e2", 502, "Second", 0, None),
            ],
        )
        mock_plex_server.history.return_value = []

        result = provider.get_episode_activity("2", library_items=[show])

        assert result["plex://episode/e1"]["last_watched"] == watched_at
        assert result["501"]["last_watched"] == watched_at
        # The unwatched episode has no activity at all
        assert "plex://episode/e2" not in result
        assert "502" not in result
        # And nothing is keyed at show level
        assert "100" not in result
        assert "plex://show/abc" not in result

    def test_episode_activity_from_history(self, provider, mock_plex_server):
        watched_at = datetime(2024, 6, 15, 12, 0, 0)
        mock_plex_server.history.return_value = [
            _history_episode("plex://episode/e1", 501, "Pilot", watched_at)
        ]

        result = provider.get_episode_activity("2")

        assert result["plex://episode/e1"]["last_watched"] == watched_at
        assert result["501"]["last_watched"] == watched_at
        # The play is NOT credited to the show (that is get_activity's job)
        assert "200" not in result
        assert "plex://show/abc" not in result

    def test_episode_activity_newest_wins_across_sources(
        self, provider, mock_plex_server
    ):
        older = datetime(2024, 1, 1, 0, 0, 0)
        newer = datetime(2024, 6, 15, 12, 0, 0)
        show = _view_state_show(
            "plex://show/abc", 100, "Test Show", 2019,
            episodes=[
                _episode_with_identity("plex://episode/e1", 501, "Pilot", 1, newer),
            ],
        )
        mock_plex_server.history.return_value = [
            _history_episode("plex://episode/e1", 501, "Pilot", older)
        ]

        result = provider.get_episode_activity("2", library_items=[show])

        assert result["501"]["last_watched"] == newer

    def test_episode_activity_ignores_non_episodes(
        self, provider, mock_plex_server
    ):
        movie = MagicMock()
        movie.type = "movie"
        movie.guid = "plex://movie/abc"
        movie.ratingKey = 300
        movie.title = "Test Movie"
        movie.year = 2020
        movie.viewedAt = datetime(2024, 6, 15, 12, 0, 0)
        mock_plex_server.history.return_value = [movie]

        result = provider.get_episode_activity("2")

        assert result == {}

    def test_episode_activity_history_window(self, provider, mock_plex_server):
        since = datetime(2024, 1, 1, 0, 0, 0)
        mock_plex_server.history.return_value = []

        provider.get_episode_activity("2", history_since=since)

        mock_plex_server.history.assert_called_once_with(
            librarySectionID=2, maxresults=100000, mindate=since
        )
