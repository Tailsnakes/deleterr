# encoding: utf-8
"""Deletion manifest: an append-only record of everything Deleterr deletes.

Every confirmed deletion appends one JSON object per line (JSON Lines) to
a manifest file stored alongside the state file
(.deleterr_deletion_manifest.jsonl, next to .deleterr_state.json).

The manifest doubles as a re-add list: each entry carries the title, year,
Sonarr/Radarr item ID and the TMDB/TVDB/IMDB ids needed to re-add the
item, plus its Plex rating key/GUID where the deleting flow knew them.

Dry-run deletions are recorded too, marked with "dry_run": true. Those
entries are simulations - nothing was deleted for them. Real deletions
have "dry_run": false.

Writing the manifest must never break a run: record() logs failures and
returns False instead of raising.
"""

import json
import os
from datetime import datetime

from app import logger
from app.state import STATE_FILE

MANIFEST_FILE = os.path.join(
    os.path.dirname(STATE_FILE), ".deleterr_deletion_manifest.jsonl"
)


class DeletionManifest:
    """Append-only JSON Lines writer for deletion records."""

    def __init__(self, manifest_file=MANIFEST_FILE):
        self._manifest_file = manifest_file

    @property
    def path(self):
        return self._manifest_file

    def record(
        self,
        *,
        library_name,
        media_type,
        title,
        year=None,
        arr_id=None,
        instance_name=None,
        plex_rating_key=None,
        plex_guid=None,
        size_bytes=0,
        dry_run=False,
        tmdb_id=None,
        tvdb_id=None,
        imdb_id=None,
    ):
        """Append one deletion entry. Returns True on success.

        Never raises: a manifest failure is logged and the run continues
        without the entry.
        """
        entry = {
            "timestamp": datetime.now().isoformat(),
            "library": library_name,
            "media_type": media_type,
            "title": title,
            "year": year,
            "arr_id": arr_id,
            "instance": instance_name,
            "plex_rating_key": (
                str(plex_rating_key) if plex_rating_key is not None else None
            ),
            "plex_guid": plex_guid,
            "tmdb_id": tmdb_id,
            "tvdb_id": tvdb_id,
            "imdb_id": imdb_id,
            "size_bytes": size_bytes or 0,
            "dry_run": bool(dry_run),
        }
        try:
            directory = os.path.dirname(self._manifest_file)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self._manifest_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except (OSError, TypeError, ValueError) as e:
            logger.error(
                f"Failed to record deletion of '{title}' in manifest "
                f"'{self._manifest_file}': {e}"
            )
            return False
        return True
