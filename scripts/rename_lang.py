#!/usr/bin/env python3
"""Rename language-tagged subtitles in a folder.

Use it to fix mismatches between what Subby (or another tool) wrote and what
Jellyfin/Plex actually picks up. By default this is a dry run — pass --apply
to actually rename.

Example:
    # Preview what would change
    python scripts/rename_lang.py "/path/to/Show" --from jpn --to ja

    # Actually rename
    python scripts/rename_lang.py "/path/to/Show" --from jpn --to ja --apply

    # Recurse into subfolders
    python scripts/rename_lang.py "/path/to/Library" --from jpn --to ja --recursive --apply
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder containing subtitle files")
    parser.add_argument("--from", dest="src", default="jpn", help="Source language tag (default: jpn)")
    parser.add_argument("--to", dest="dst", default="ja", help="Target language tag (default: ja)")
    parser.add_argument("--recursive", action="store_true", help="Descend into subfolders")
    parser.add_argument("--apply", action="store_true", help="Actually rename (otherwise dry run)")
    args = parser.parse_args()

    folder: Path = args.folder
    if not folder.is_dir():
        print(f"error: {folder} is not a directory", file=sys.stderr)
        return 2

    src = args.src.strip(".")
    dst = args.dst.strip(".")
    if not src or not dst:
        print("error: --from and --to must be non-empty", file=sys.stderr)
        return 2
    if src == dst:
        print("error: --from and --to are the same", file=sys.stderr)
        return 2

    # Match `<basename>.<src>.<ext>` for each known subtitle extension.
    candidates: list[Path] = []
    for ext in SUBTITLE_EXTS:
        pattern = f"*.{src}{ext}"
        candidates.extend(folder.rglob(pattern) if args.recursive else folder.glob(pattern))

    n_renamed = n_skipped = n_collision = 0
    for path in sorted(set(candidates)):
        if path.is_symlink() or not path.is_file():
            continue
        stem = path.stem  # `<basename>.<src>`
        if not stem.endswith(f".{src}"):
            continue
        new_stem = stem[: -len(f".{src}")] + f".{dst}"
        target = path.with_name(new_stem + path.suffix)
        if target.exists():
            print(f"SKIP  {path.name} → already exists: {target.name}")
            n_collision += 1
            continue
        if args.apply:
            path.rename(target)
            print(f"OK    {path.name} → {target.name}")
            n_renamed += 1
        else:
            print(f"DRY   {path.name} → {target.name}")
            n_skipped += 1

    if args.apply:
        print(f"\nDone. renamed={n_renamed} collisions={n_collision}")
    else:
        print(f"\nDry run. would-rename={n_skipped} collisions={n_collision}")
        print("Pass --apply to actually rename.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
