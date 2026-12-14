"""Diagnose why a show produces no Deleterr episode-mode candidates.

Read-only. For one show title, prints both sides of the match:

  Plex   - the show's external IDs, labels and collections (the TV
           library's exclusions act on these), and its watched
           episodes from view state.
  Sonarr - whether the series exists, and for season 1 (or --season)
           each episode's number, monitored flag and episodeFileId
           (0 means Sonarr has no file for that episode).

Comparing the two sides distinguishes the usual causes: series not in
Sonarr, series excluded via label/collection, no files in Sonarr, or
Plex/Sonarr episode numbering mismatch.

Usage:
    python scripts/diagnose_show.py --title "Dragon Ball Z Kai"
                                    [--config config/settings.yaml]
                                    [--section "TV Shows"] [--season 1]
"""

import argparse
import sys

import requests
import yaml
from plexapi.server import PlexServer


def tvdb_id_from_guids(guids):
    for guid in guids or []:
        gid = getattr(guid, "id", "") or ""
        if gid.startswith("tvdb://"):
            return gid.split("://", 1)[1]
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True, help="Show title to look up")
    parser.add_argument("--config", default="config/settings.yaml")
    parser.add_argument("--section", default="TV Shows")
    parser.add_argument("--season", type=int, default=1)
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as fh:
        settings = yaml.safe_load(fh)

    needle = args.title.strip().lower()

    # ---- Plex side -------------------------------------------------------
    plex_cfg = settings.get("plex") or {}
    plex = PlexServer(plex_cfg["url"], plex_cfg["token"])
    section = plex.library.section(args.section)
    plex_show = None
    for show in section.all():
        if show.title.lower() == needle or needle in show.title.lower():
            plex_show = show
            break
    plex_watched = set()
    plex_tvdb = None
    if plex_show is None:
        print(f"Plex: no show matching '{args.title}' in section '{args.section}'")
    else:
        plex_tvdb = tvdb_id_from_guids(getattr(plex_show, "guids", []))
        labels = [getattr(lab, "tag", str(lab)) for lab in getattr(plex_show, "labels", [])]
        collections = [getattr(col, "tag", str(col)) for col in getattr(plex_show, "collections", [])]
        print(f"Plex: '{plex_show.title}' ({getattr(plex_show, 'year', '?')}) "
              f"tvdb={plex_tvdb} guid={getattr(plex_show, 'guid', '?')}")
        print(f"  labels: {labels}")
        print(f"  collections: {collections}")
        for ep in plex_show.episodes():
            if getattr(ep, "viewCount", 0):
                season = getattr(ep, "seasonNumber", None) or getattr(ep, "parentIndex", 0)
                number = getattr(ep, "episodeNumber", None) or getattr(ep, "index", 0)
                plex_watched.add((season, number))
        print(f"  watched episodes: {len(plex_watched)} "
              f"(season {args.season}: "
              f"{sorted(n for s, n in plex_watched if s == args.season)})")

    # ---- Sonarr side -----------------------------------------------------
    sonarr_cfg = (settings.get("sonarr") or [{}])[0]
    base = sonarr_cfg["url"].rstrip("/")
    headers = {"X-Api-Key": sonarr_cfg["api_key"]}
    series_list = requests.get(f"{base}/api/v3/series", headers=headers, timeout=30).json()
    matches = [s for s in series_list
               if needle in (s.get("title") or "").lower()
               or (plex_tvdb and str(s.get("tvdbId")) == str(plex_tvdb))]
    if not matches:
        print(f"Sonarr: NO series matching '{args.title}'"
              + (f" or tvdbId {plex_tvdb}" if plex_tvdb else ""))
        print("Verdict: the series is not in Sonarr - Deleterr can only "
              "delete files Sonarr manages.")
        return 0
    for series in matches:
        print(f"Sonarr: '{series.get('title')}' ({series.get('year')}) "
              f"id={series.get('id')} tvdb={series.get('tvdbId')} "
              f"path={series.get('path')} monitored={series.get('monitored')} "
              f"seriesType={series.get('seriesType')}")
        episodes = requests.get(f"{base}/api/v3/episode",
                                params={"seriesId": series["id"]},
                                headers=headers, timeout=30).json()
        season_eps = [e for e in episodes if e.get("seasonNumber") == args.season]
        season_eps.sort(key=lambda e: e.get("episodeNumber") or 0)
        with_files = 0
        for ep in season_eps:
            file_id = ep.get("episodeFileId") or 0
            if file_id:
                with_files += 1
            watched = (args.season, ep.get("episodeNumber")) in plex_watched
            print(f"  S{args.season:02d}E{ep.get('episodeNumber'):02d}  "
                  f"fileId={file_id}  monitored={ep.get('monitored')}  "
                  f"plex_watched={watched}  {ep.get('title')}")
        print(f"  season {args.season}: {len(season_eps)} episodes, "
              f"{with_files} with files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
