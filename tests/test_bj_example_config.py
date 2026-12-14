"""The shipped example config for BJ's setup must stay valid.

Loads config/examples/bj-settings.yaml through the real config loader
and full validation (connections mocked) so the example can never rot
into a config Deleterr would reject - and so its protection story
(protected Elijah's Shows library, no Movies library) is pinned down.
"""
import os
from unittest.mock import patch

from app.config import Config, load_config

EXAMPLE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "config", "examples", "bj-settings.yaml",
)


def _load():
    return load_config(EXAMPLE)


def test_bj_example_config_loads():
    config = _load()
    libraries = {lib["name"]: lib for lib in config.settings["libraries"]}

    # TV: delete watched shows once the last watch is 1+ days old.
    tv = libraries["TV Shows"]
    assert tv["watch_status"] == "watched"
    assert tv["last_watched_threshold"] == 1
    assert "added_at_threshold" not in tv
    # ...per EPISODE, not per series: episode mode keeps the series and
    # deletes each episode 24-48h after it was watched.
    assert tv["episode_mode"] is True

    # Elijah's Shows: archival, hard-protected in code.
    assert libraries["Elijah's Shows"]["protected"] is True

    # Movies are manual-only: no library entry may reference Radarr.
    assert all("radarr" not in lib for lib in config.settings["libraries"])

    # The example ships safe: dry-run on, placeholders instead of secrets.
    assert config.settings["dry_run"] is True
    assert config.settings["plex"]["token"] == "YOUR_PLEX_TOKEN"


@patch("app.config.test_radarr_connection", return_value=True)
@patch.object(Config, "test_api_connection", return_value=True)
@patch("app.modules.plex_watch_provider.PlexServer")
def test_bj_example_config_validates(mock_plex_server, _sonarr, _radarr):
    """Full Config.validate() passes with all connections mocked OK."""
    config = _load()
    config.validate()
