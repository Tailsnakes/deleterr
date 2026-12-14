"""Read-only report of watched episodes in a Plex TV library.

Reads the Plex URL/token from a Deleterr settings file and prints every
episode Plex marks as watched (viewCount > 0) in the chosen section,
with its last-watched timestamp and age. Episodes at or past the
--threshold-days age are listed again in a summary: those are the
episodes Deleterr's episode mode should treat as eligible (provided
Sonarr still has the episode's file and the show passes exclusions).

Nothing is written or changed - this only reads Plex view state.

Usage:
    python scripts/plex_watched_report.py [--config config/settings.yaml]
                                           [--section "TV Shows"]
                                           [--threshold-days 1]
"""

import argparse
import sys
from datetime import datetime

import yaml
from plexapi.server import PlexServer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/settings.yaml",
                        help="Deleterr settings file with the plex: url/token")
    parser.add_argument("--section", default="TV Shows",
                        help="Plex library section title to inspect")
    parser.add_argument("--threshold-days", type=int, default=1,
                        help="Age in days at which an episode counts as eligible")
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as fh:
        settings = yaml.safe_load(fh)
    plex_cfg = settings.get("plex") or {}
    if not plex_cfg.get("url") or not plex_cfg.get("token"):
        print("Config has no plex.url / plex.token - cannot connect.", file=sys.stderr)
        return 1

    plex = PlexServer(plex_cfg["url"], plex_cfg["token"])
    try:
        section = plex.library.section(args.section)
    except Exception as exc:  # section title not found
        print(f"Could not open Plex section '{args.section}': {exc}", file=sys.stderr)
        return 1

    now = datetime.now()
    eligible = []  # (show, season, episode, title, last_viewed, age_days)
    watched_total = 0

    for show in section.all():
        rows = []
        try:
            episodes = show.episodes()
        except Exception as exc:
            print(f"{show.title}: could not list episodes ({exc})")
            continue
        for ep in episodes:
            if not getattr(ep, "viewCount", 0):
                continue
            watched_total += 1
            last = getattr(ep, "lastViewedAt", None)
            season = getattr(ep, "seasonNumber", None)
            if season is None:
                season = getattr(ep, "parentIndex", 0)
            number = getattr(ep, "episodeNumber", None)
            if number is None:
                number = getattr(ep, "index", 0)
            if last is None:
                rows.append((season, number, ep.title, ep.viewCount, None, None))
                continue
            age_days = (now - last).total_seconds() / 86400.0
            rows.append((season, number, ep.title, ep.viewCount, last, age_days))
            if (now - last).days >= args.threshold_days:
                eligible.append((show.title, season, number, ep.title, last, age_days))
        if rows:
            print(f"\n{show.title}")
            for season, number, title, views, last, age_days in sorted(rows):
                if last is None:
                    print(f"  S{season:02d}E{number:02d}  {title}  "
                          f"(watched x{views}, no last-watched time)")
                else:
                    print(f"  S{season:02d}E{number:02d}  {title}  "
                          f"(watched x{views}, last {last:%Y-%m-%d %H:%M}, "
                          f"{age_days:.1f} days ago)")

    print(f"\nWatched episodes in '{args.section}': {watched_total}")
    print(f"\nWatched >= {args.threshold_days} day(s) ago "
          f"(episode-mode eligible if Sonarr still has the file):")
    if not eligible:
        print("  (none)")
    for show_title, season, number, title, last, age_days in sorted(eligible):
        print(f"  {show_title} S{season:02d}E{number:02d}  {title}  "
              f"(last {last:%Y-%m-%d %H:%M}, {age_days:.1f} days ago)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
