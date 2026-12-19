"""List Markdown files and exact duplicates without printing their contents."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

EXCLUDE = {".git", ".hg", ".svn", ".venv", "node_modules", "__pycache__"}


def inventory(roots):
    seen, hashes, skipped = set(), {}, {}

    def error(exc):
        skipped[str(exc.filename)] = exc.strerror

    def inspect(path):
        if path in seen:
            return
        seen.add(path)
        try:
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                skipped[str(path)] = "symlink"
            elif stat.S_ISDIR(mode):
                if path.name in EXCLUDE:
                    skipped[str(path)] = "excluded directory"
                    return
                with os.scandir(path) as entries:
                    children = sorted(Path(entry.path) for entry in entries)
                for child in children:
                    inspect(child)
            elif path.suffix.lower() in {".md", ".markdown"}:
                if not stat.S_ISREG(mode):
                    skipped[str(path)] = "not a regular file"
                    return
                digest = sha256()
                with path.open("rb") as source:
                    for block in iter(lambda: source.read(65536), b""):
                        digest.update(block)
                hashes.setdefault(digest.hexdigest(), []).append(str(path))
            elif path in roots:
                skipped[str(path)] = "unsupported file"
        except OSError as exc:
            error(exc)

    for root in roots:
        if any(parent.is_symlink() for parent in reversed(root.parents)):
            skipped[str(root)] = "symlink parent"
        else:
            inspect(root)
    return {"files": sorted(p for group in hashes.values() for p in group),
            "identical": [group for group in hashes.values() if len(group) > 1],
            "skipped": skipped}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps(inventory([p.absolute() for p in args.paths]),
                     ensure_ascii=False, indent=2))
