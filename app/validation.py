# encoding: utf-8
"""One-shot configuration validation (``deleterr --validate``).

Loads the config, checks it against the schema, verifies connectivity to
Plex/Sonarr/Radarr (and any other configured provider), and prints what
each library would do on a normal run - without deleting, tagging, or
scheduling anything. Returns 0 when everything checks out, 1 otherwise.

Unlike startup validation this never retries transient errors and never
hangs: it is meant to be run by a human at a terminal who wants an
immediate answer.
"""

import os

import yaml

import app.config as _config_module
from app import logger
from app.config import load_yaml
from app.schema import find_unknown_keys


class _ValidationAbort(Exception):
    """Raised in place of the hang/exit paths while validating."""


def _abort(msg, record=True):
    raise _ValidationAbort(str(msg))


def describe_library(library):
    """One-line summary of what a normal run would do with a library."""
    name = library.get("name", "Unknown")
    if library.get("protected"):
        return f"{name}: PROTECTED - never processed, nothing is ever deleted"

    kind = "Sonarr" if library.get("sonarr") else "Radarr"
    instance = library.get("sonarr") or library.get("radarr") or "?"
    parts = [
        f"{name} ({kind} instance '{instance}')",
        f"action_mode={library.get('action_mode')}",
    ]
    if library.get("watch_status"):
        parts.append(f"watch_status={library['watch_status']}")
    if library.get("last_watched_threshold") is not None:
        parts.append(
            f"eligible once last watched >= {library['last_watched_threshold']}d ago"
        )
    if library.get("added_at_threshold") is not None:
        parts.append(f"added_at_threshold={library['added_at_threshold']}d")
    parts.append(f"max_actions_per_run={library.get('max_actions_per_run', 10)}")
    if library.get("episode_mode"):
        parts.append(
            "episode_mode: watched episodes are deleted individually, "
            "the series is kept and stays monitored"
        )
        if library.get("leaving_soon"):
            parts.append("leaving_soon IGNORED in episode mode")
    elif library.get("leaving_soon"):
        parts.append("leaving_soon enabled")
    exclude = library.get("exclude") or {}
    counts = {
        key: len(value)
        for key, value in exclude.items()
        if isinstance(value, list) and value
    }
    if counts:
        parts.append(
            "exclusions: "
            + ", ".join(f"{key}={counts[key]}" for key in sorted(counts))
        )
    return "; ".join(parts)


def print_library_plan(config):
    """Log what each configured library would do on a normal run."""
    libraries = config.settings.get("libraries", [])
    logger.info(
        "Global dry_run: %s", config.settings.get("dry_run", True)
    )
    if not libraries:
        logger.warning("No libraries configured - a normal run would do nothing.")
        return
    logger.info("What each library would do on a normal run:")
    for library in libraries:
        logger.info(f"  - {describe_library(library)}")


def run_validation(config_path):
    """Validate the config at config_path. Returns a process exit code."""
    try:
        with open(config_path, "r", encoding="utf8") as stream:
            config = load_yaml(stream)
    except FileNotFoundError:
        logger.error(f"Configuration file not found: {config_path}")
        return 1
    except yaml.YAMLError as exc:
        logger.error(f"YAML parsing error in {config_path}: {exc}")
        return 1

    if not isinstance(config.settings, dict):
        logger.error(
            f"Configuration in {config_path} is not a YAML mapping - "
            "check the file contents."
        )
        return 1

    logger.info(f"Validating configuration: {os.path.abspath(config_path)}")

    unknown = find_unknown_keys(config.settings)
    for key in unknown:
        logger.error(key.message())
    if unknown:
        logger.error("Validation failed: unknown configuration keys.")
        return 1

    config._normalize_seerr_config()

    # Startup validation hangs (Docker) or exits on permanent errors; a
    # human running --validate wants the error and an exit code instead.
    original_hang = _config_module.hang_on_error
    original_exit = _config_module.exit_for_restart
    _config_module.hang_on_error = _abort
    _config_module.exit_for_restart = _abort
    try:
        ok = config.validate_config()
    except _ValidationAbort as exc:
        logger.error(f"Invalid configuration: {exc}")
        ok = False
    finally:
        _config_module.hang_on_error = original_hang
        _config_module.exit_for_restart = original_exit

    print_library_plan(config)

    if ok:
        logger.info(
            "Validation OK - configuration is usable. "
            "Nothing was deleted or changed."
        )
        return 0
    logger.error(
        "Validation FAILED - see the errors above. "
        "Nothing was deleted or changed."
    )
    return 1
