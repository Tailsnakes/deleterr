# encoding: utf-8

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, Optional

from plexapi.server import PlexServer

from app import logger
from app.modules.tautulli import TautulliApiError

_METADATA_KEY_PREFIX = "/library/metadata/"


class PlexWatchHistoryError(TautulliApiError):
    """Raised when Plex watch history can't be tied back to library items.

    Treating those plays as missing would make watched shows look never
    watched (fail open), so the library must be skipped instead. Subclasses
    TautulliApiError so the existing per-library watch-provider error handling
    (scheduled runs and --free-up) skips the library.
    """


def _coerce_datetime(value) -> Optional[datetime]:
    """Normalize a plexapi timestamp attribute to a datetime.

    plexapi already converts lastViewedAt to a datetime, but accept raw
    epoch values too so plain dict-like items and test doubles work.
    Anything else (None, Mock objects, strings) is not a timestamp.
    """
    if isinstance(value, datetime):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(float(value))
    return None


def _view_state_last_watched(item) -> Optional[datetime]:
    """Last-watched time from an item's own Plex view state, or None.

    Plex records view state on the library items themselves (viewCount /
    lastViewedAt), independent of the history feed. A show carries no
    meaningful view state of its own, so its last watched time is the
    newest lastViewedAt across its episodes.
    """
    last = _coerce_datetime(getattr(item, "lastViewedAt", None))
    view_count = getattr(item, "viewCount", None)
    watched = (
        isinstance(view_count, int)
        and not isinstance(view_count, bool)
        and view_count > 0
    ) or last is not None

    if getattr(item, "type", None) == "show":
        episodes_fn = getattr(item, "episodes", None)
        if callable(episodes_fn):
            try:
                episodes = episodes_fn() or []
            except Exception as err:  # e.g. item not connected to a server
                logger.debug(f"Could not list episodes for view state: {err}")
                episodes = []
            for episode in episodes:
                episode_last = _view_state_last_watched(episode)
                if episode_last is not None and (last is None or episode_last > last):
                    last = episode_last
                    watched = True

    return last if watched else None


# View state is read per item (a show walks its episodes over the API),
# so merges fan out over a small thread pool. Defined once here; a Plex
# server handles a handful of concurrent metadata requests easily.
VIEW_STATE_MAX_WORKERS = 6


def _safe_view_state_last_watched(item) -> Optional[datetime]:
    """_view_state_last_watched that never raises.

    One item whose metadata cannot be read must not lose the view state
    of every other item in the library - it simply contributes nothing,
    exactly as if its episodes could not be listed.
    """
    try:
        return _view_state_last_watched(item)
    except Exception as err:
        logger.debug(f"Could not read view state for an item: {err}")
        return None


def _show_rating_key(item) -> Optional[str]:
    """Return the show rating key for an episode history entry.

    Plex's history endpoint omits grandparentRatingKey for episodes, but
    grandparentKey ('/library/metadata/<ratingKey>') is present (#317).
    """
    rating_key = getattr(item, "grandparentRatingKey", None)
    if isinstance(rating_key, int) or (isinstance(rating_key, str) and rating_key.isdigit()):
        return str(rating_key)
    grandparent_key = getattr(item, "grandparentKey", None)
    if isinstance(grandparent_key, str) and grandparent_key.startswith(_METADATA_KEY_PREFIX):
        candidate = grandparent_key[len(_METADATA_KEY_PREFIX):].strip("/")
        if candidate.isdigit():
            return candidate
    return None


class PlexWatchProvider:
    """Watch data provider using Plex API directly (no Tautulli needed)."""

    def __init__(self, plex_url, plex_token, ssl_verify=False):
        session = None
        if not ssl_verify:
            import requests

            session = requests.Session()
            session.verify = False
        self.plex = PlexServer(plex_url, plex_token, session=session)
        self._account_id_cache = {}

    def test_connection(self):
        self.plex.library.sections()

    def refresh_library(self, section_id):
        self.plex.library.sectionByID(int(section_id)).refresh()

    def get_activity(self, section, library_items=None, history_since=None) -> Dict[str, Dict]:
        """Get watch activity for a library section.

        Combines two sources into the same format as Tautulli: a dict keyed
        by GUID and rating key, with values containing last_watched, title,
        and year.

        1. The library items' own Plex view state (viewCount/lastViewedAt).
           This is the authoritative source: it is recorded on the items
           themselves, so it cannot lose the link between an episode play
           and its show the way the history feed can.
        2. Plex's history feed, which supplements view state (it covers
           plays by every account, while item view state reflects the
           server owner's account). History plays that cannot be attributed
           to a show are ignored with a warning - they can no longer make a
           watched show look unwatched, because source 1 covers the show.

        history_since, when given, bounds the history fetch (it is passed
        to Plex as mindate): plays older than it cannot change any
        decision for the library being processed, so they are not
        fetched. View state (source 1) is not bounded - it is read from
        the items themselves.
        """
        history_kwargs = {"librarySectionID": int(section), "maxresults": 100000}
        if history_since is not None:
            history_kwargs["mindate"] = history_since
        history = self.plex.history(**history_kwargs)

        last_activity = {}
        unresolved_shows = set()
        for item in history:
            viewed_at = item.viewedAt
            if not viewed_at:
                continue
            if isinstance(viewed_at, datetime):
                last_watched = viewed_at
            else:
                last_watched = datetime.fromtimestamp(float(viewed_at))

            is_episode = item.type == "episode"
            title = item.grandparentTitle if is_episode else item.title
            year = getattr(item, "year", None)
            if is_episode:
                year = getattr(item, "grandparentYear", year)

            activity_entry = {
                "last_watched": last_watched,
                "title": title,
                "year": year,
            }

            # Key by GUID
            guid = getattr(item, "guid", None)
            if guid:
                self._update_if_newer(last_activity, guid, activity_entry)

            # Key by rating key (the show's for episodes, ratingKey for movies)
            if is_episode:
                show_guid = getattr(item, "grandparentGuid", None)
                if isinstance(show_guid, str) and show_guid:
                    self._update_if_newer(last_activity, show_guid, activity_entry)
                show_key = _show_rating_key(item)
                if show_key:
                    self._update_if_newer(last_activity, show_key, activity_entry)
                elif not (isinstance(show_guid, str) and show_guid):
                    unresolved_shows.add(title or "<unknown show>")
            else:
                rating_key = getattr(item, "ratingKey", None)
                if rating_key:
                    self._update_if_newer(
                        last_activity, str(rating_key), activity_entry
                    )

        if unresolved_shows:
            # LOCAL PATCH (BJ, 2026-12-13): upstream raises PlexWatchHistoryError
            # here, which skips the entire library. Patched to a warning so the
            # library is processed and the unresolvable plays are ignored.
            # Since the view-state merge below, a show named here is only at
            # risk of looking unwatched if its plays came from an account
            # other than the server owner's AND none of its episodes carry
            # view state. This warning lists every such show (upstream
            # truncated to 5).
            names = ", ".join(sorted(str(n) for n in unresolved_shows))
            logger.warning(
                f"Plex watch history for section {section} has episode plays that "
                f"can't be matched to a show ({names}). Those plays are "
                f"being IGNORED and the library processed anyway. Shows are "
                f"still credited via their own Plex view state where present."
            )

        if library_items:
            self._merge_view_state(last_activity, library_items)

        logger.debug("Processed %d unique items from Plex history", len(last_activity))
        return last_activity

    def get_episode_activity(self, section, library_items=None, history_since=None) -> Dict[str, Dict]:
        """Get per-episode watch activity for a library section.

        Unlike get_activity - which credits episode plays to their SHOW -
        this keys activity by the EPISODE's own GUID and rating key, so
        callers (episode mode) can decide per episode. The two sources
        are merged exactly like get_activity, newest last_watched wins:

        1. Each episode's own Plex view state (viewCount/lastViewedAt),
           read from the episodes of the shows in library_items. This is
           the authoritative source, as in get_activity.
        2. Plex's history feed: an episode play carries the episode's
           own guid/ratingKey, so unlike show attribution it keys the
           episode directly and cannot be lost.

        Non-episode items never appear in the result.
        """
        history_kwargs = {"librarySectionID": int(section), "maxresults": 100000}
        if history_since is not None:
            history_kwargs["mindate"] = history_since
        history = self.plex.history(**history_kwargs)

        episode_activity = {}
        for item in history:
            if item.type != "episode":
                continue
            viewed_at = item.viewedAt
            if not viewed_at:
                continue
            if isinstance(viewed_at, datetime):
                last_watched = viewed_at
            else:
                last_watched = datetime.fromtimestamp(float(viewed_at))

            entry = {
                "last_watched": last_watched,
                "title": item.title,
                "year": getattr(item, "year", None),
            }
            guid = getattr(item, "guid", None)
            if guid:
                self._update_if_newer(episode_activity, guid, entry)
            rating_key = getattr(item, "ratingKey", None)
            if rating_key:
                self._update_if_newer(episode_activity, str(rating_key), entry)

        if library_items:
            episodes = []
            for show in library_items:
                episodes_fn = getattr(show, "episodes", None)
                if not callable(episodes_fn):
                    continue
                try:
                    episodes.extend(episodes_fn() or [])
                except Exception as err:  # e.g. item not connected to a server
                    logger.debug(
                        f"Could not list episodes for episode activity: {err}"
                    )
            self._merge_view_state(episode_activity, episodes)

        logger.debug(
            "Processed %d unique episodes from Plex", len(episode_activity)
        )
        return episode_activity

    def _merge_view_state(self, last_activity, library_items):
        """Merge each library item's own Plex view state into the activity.

        Keyed exactly like the history-derived entries (GUID and rating
        key) so find_watched_data matches them the same way, keeping the
        newest last_watched from either source.

        The per-item reads run on a small thread pool; the results are
        merged back in library order, so the activity produced is
        identical to a sequential walk.
        """
        items = list(library_items)
        if not items:
            return
        if len(items) == 1:
            view_states = [_safe_view_state_last_watched(items[0])]
        else:
            with ThreadPoolExecutor(max_workers=VIEW_STATE_MAX_WORKERS) as pool:
                view_states = list(
                    pool.map(_safe_view_state_last_watched, items)
                )

        merged = 0
        for item, last_watched in zip(items, view_states):
            if last_watched is None:
                continue
            entry = {
                "last_watched": last_watched,
                "title": getattr(item, "title", None),
                "year": getattr(item, "year", None),
            }
            guid = getattr(item, "guid", None)
            if isinstance(guid, str) and guid:
                self._update_if_newer(last_activity, guid, entry)
            rating_key = getattr(item, "ratingKey", None)
            if isinstance(rating_key, bool):
                rating_key = None
            if isinstance(rating_key, int) or (
                isinstance(rating_key, str) and rating_key.isdigit()
            ):
                self._update_if_newer(last_activity, str(rating_key), entry)
            merged += 1
        if merged:
            logger.debug(
                "Merged Plex view state for %d library items", merged
            )

    def has_user_watched(self, section, rating_key, grandparent_rating_key, user):
        """Check if a specific user has watched a media item.

        Args:
            section: Plex library section ID
            rating_key: Rating key for movies
            grandparent_rating_key: Grandparent rating key for TV shows
            user: Plex username to check

        Returns:
            True if the user has watched the item, False otherwise
        """
        if not user:
            return False

        key = grandparent_rating_key or rating_key
        if not key:
            return False

        account_id = self._get_account_id(user)
        if account_id is None:
            logger.warning(f"Could not find Plex account for user '{user}'")
            return False

        try:
            results = self.plex.history(
                librarySectionID=int(section),
                ratingKey=int(key),
                accountID=account_id,
                maxresults=1,
            )
            return len(results) > 0
        except Exception as e:
            logger.warning(
                f"Failed to check Plex watch history for user '{user}' "
                f"(key: {key}): {e}"
            )
            return False

    def _get_account_id(self, username) -> Optional[int]:
        """Resolve a Plex username to a SystemAccount ID, with caching."""
        if username in self._account_id_cache:
            return self._account_id_cache[username]

        try:
            for account in self.plex.systemAccounts():
                if account.name == username:
                    self._account_id_cache[username] = account.id
                    return account.id
            # Lookup succeeded but user was not found - cache the negative result
            self._account_id_cache[username] = None
            return None
        except Exception as e:
            # Do not cache on failure so subsequent calls can retry the API
            logger.warning(f"Failed to fetch Plex system accounts: {e}")
            return None

    @staticmethod
    def _update_if_newer(activity_dict, key, entry):
        """Only update the entry if it's newer than the existing one."""
        if key not in activity_dict or entry["last_watched"] > activity_dict[key]["last_watched"]:
            activity_dict[key] = entry
