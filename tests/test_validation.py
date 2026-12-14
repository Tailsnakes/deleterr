"""Tests for config path resolution and `deleterr --validate`.

The default config search fixes the Windows trap where running without
--config looked only for the Docker path (/config/settings.yaml, i.e.
C:\\config\\settings.yaml) and idled when it was not there.
"""
import logging
import os
from unittest.mock import patch

import pytest

import app.config as config_module
from app.config import Config, config_search_paths, resolve_config_path
from app.validation import describe_library, run_validation

VALID_YAML = """
plex:
  url: "http://localhost:32400"
  token: "YOUR_PLEX_TOKEN"
sonarr:
  - name: "Sonarr"
    url: "http://localhost:8989"
    api_key: "YOUR_SONARR_API_KEY"
radarr:
  - name: "Radarr"
    url: "http://localhost:7878"
    api_key: "YOUR_RADARR_API_KEY"
dry_run: true
libraries:
  - name: "TV Shows"
    sonarr: "Sonarr"
    action_mode: "delete"
    watch_status: watched
    last_watched_threshold: 1
  - name: "Elijah's Shows"
    sonarr: "Sonarr"
    action_mode: "delete"
    protected: true
"""


class TestResolveConfigPath:
    def test_explicit_path_used_as_given(self, tmp_path):
        explicit = str(tmp_path / "custom.yaml")
        assert resolve_config_path(explicit) == explicit

    def test_finds_config_in_cwd(self, tmp_path, monkeypatch):
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        expected = config_dir / "settings.yaml"
        expected.write_text("dry_run: true\n")
        monkeypatch.chdir(tmp_path)

        assert resolve_config_path(None) == os.path.normpath(str(expected))

    def test_returns_none_and_lists_paths_when_nothing_exists(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            config_module,
            "config_search_paths",
            lambda: [str(tmp_path / "a.yaml"), str(tmp_path / "b.yaml")],
        )

        assert resolve_config_path(None) is None
        assert config_module.config_search_paths() == [
            str(tmp_path / "a.yaml"),
            str(tmp_path / "b.yaml"),
        ]

    def test_search_paths_end_with_docker_layout(self):
        paths = config_search_paths()
        assert paths[-1] == os.path.normpath("/config/settings.yaml")
        assert paths[0].endswith(os.path.join("config", "settings.yaml"))


class TestDescribeLibrary:
    def test_protected_library(self):
        line = describe_library({"name": "Elijah's Shows", "protected": True})
        assert "PROTECTED" in line
        assert "never processed" in line

    def test_watched_tv_library(self):
        line = describe_library(
            {
                "name": "TV Shows",
                "sonarr": "Sonarr",
                "action_mode": "delete",
                "watch_status": "watched",
                "last_watched_threshold": 1,
            }
        )
        assert "TV Shows" in line
        assert "watch_status=watched" in line
        assert ">= 1d ago" in line


@pytest.fixture
def valid_config_file(tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text(VALID_YAML)
    return str(path)


class TestRunValidation:
    def test_missing_file_returns_1(self, tmp_path):
        assert run_validation(str(tmp_path / "nope.yaml")) == 1

    def test_malformed_yaml_returns_1(self, tmp_path):
        path = tmp_path / "settings.yaml"
        path.write_text("plex: [unclosed\n")
        assert run_validation(str(path)) == 1

    def test_unknown_key_returns_1(self, tmp_path):
        path = tmp_path / "settings.yaml"
        path.write_text(VALID_YAML + "\nbogus_key: true\n")
        assert run_validation(str(path)) == 1

    @patch("app.config.test_radarr_connection", return_value=True)
    @patch.object(Config, "test_api_connection", return_value=True)
    @patch("app.modules.plex_watch_provider.PlexServer")
    def test_valid_config_returns_0_and_prints_plan(
        self, _plex, _sonarr, _radarr, valid_config_file, caplog
    ):
        with caplog.at_level(logging.INFO, logger="deleterr"):
            result = run_validation(valid_config_file)

        assert result == 0
        assert "Validation OK" in caplog.text
        assert "Elijah's Shows: PROTECTED" in caplog.text
        assert "TV Shows (Sonarr instance 'Sonarr')" in caplog.text

    @patch("app.config.test_radarr_connection", return_value=True)
    @patch.object(Config, "test_api_connection", return_value=False)
    @patch("app.modules.plex_watch_provider.PlexServer")
    def test_unreachable_service_returns_1(
        self, _plex, _sonarr, _radarr, valid_config_file, caplog
    ):
        with caplog.at_level(logging.INFO, logger="deleterr"):
            result = run_validation(valid_config_file)

        assert result == 1
        assert "Validation FAILED" in caplog.text

    @patch("app.config.test_radarr_connection", return_value=True)
    @patch.object(Config, "test_api_connection", return_value=True)
    @patch("app.modules.plex_watch_provider.PlexServer")
    def test_validation_never_hangs_on_permanent_errors(
        self, _plex, _sonarr, _radarr, tmp_path
    ):
        """A config whose library validation would normally hang the
        process (invalid action_mode) must abort with exit code 1."""
        path = tmp_path / "settings.yaml"
        path.write_text(
            VALID_YAML.replace('action_mode: "delete"', 'action_mode: "bogus"', 1)
        )

        assert run_validation(str(path)) == 1
