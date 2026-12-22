#!/usr/bin/env python3
"""List visibly changed pages in a same-length revision, optionally checking a page allowlist."""

import argparse
from pathlib import Path
import pymupdf as pdf


def compare(old, new, allowed=None):
    with pdf.open(old) as a, pdf.open(new) as b:
        if len(a) != len(b):
            raise ValueError("page count changed; review by bookmark instead")
        if [x[2] for x in a.get_toc()] != [x[2] for x in b.get_toc()]:
            raise ValueError("bookmark positions changed")
        changed = [
            n
            for n, (p, q) in enumerate(zip(a, b), 1)
            if p.rect != q.rect
            or p.get_pixmap(dpi=144).digest != q.get_pixmap(dpi=144).digest
        ]
    print("Changed pages", changed)
    if allowed is not None and (not changed or not set(changed).issubset(allowed)):
        raise ValueError("no changes or unexpected changes")
    return changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--allow", nargs="+", type=int)
    args = parser.parse_args()
    compare(args.old, args.new, args.allow)
