"""DSonarr wrapper delegation tests."""
from unittest.mock import patch

from app.modules.sonarr import DSonarr


def test_get_episode_file_delegates_to_pyarr():
    """Episode mode reads file sizes from the episodeFile resource;
    the wrapper must pass the ID through to pyarr's get_episode_file."""
    with patch("app.modules.sonarr.SonarrAPI") as api_cls:
        api_cls.return_value.get_episode_file.return_value = {
            "id": 900,
            "size": 123,
            "path": "/tv/Test Show/S01E01.mkv",
        }
        client = DSonarr("Sonarr", "http://sonarr", "key")

        result = client.get_episode_file(900)

        assert result == {"id": 900, "size": 123, "path": "/tv/Test Show/S01E01.mkv"}
        api_cls.return_value.get_episode_file.assert_called_once_with(900)
