#!/usr/bin/env python3
"""Build ordered A4 PDFs and a separate local verification report from a JSON plan."""

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unicodedata

import pymupdf as pdf


def filename(s):
    s = unicodedata.normalize("NFC", s.strip())
    if (
        not s
        or re.search(r'[/\\:*?"<>|\x00-\x1f]', s)
        or s.startswith(".")
        or s.endswith(".")
    ):
        raise ValueError(f"unsafe filename component {s!r}")
    return s


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pages(doc, spec):
    nums = spec.get("pages")
    if "pages" not in spec:
        nums = list(range(1, len(doc) + 1))
    if (
        not isinstance(nums, list)
        or not nums
        or any(type(n) is not int or not 1 <= n <= len(doc) for n in nums)
    ):
        raise ValueError(f"invalid 1-based page selection for {spec['file']}")
    if len(set(nums)) != len(nums):
        raise ValueError("duplicate page in a selection")
    return nums


class Inputs:
    def __init__(self, base, stack):
        self.base = base.resolve()
        self.stack = stack
        self.docs = {}

    def read(self, spec):
        path = (self.base / spec["file"]).resolve(strict=True)
        if not path.is_relative_to(self.base) or path.suffix.lower() != ".pdf":
            raise ValueError("stage PDFs under the plan directory")
        if path not in self.docs:
            doc = self.stack.enter_context(pdf.open(path))
            if doc.needs_pass or not doc.is_pdf:
                raise ValueError(f"unreadable PDF {path.name}")
            self.docs[path] = (doc, sha(path))
        doc, digest = self.docs[path]
        if "sha256" in spec and digest != spec["sha256"].lower():
            raise ValueError(f"source changed {path.name}")
        return doc, digest, pages(doc, spec)


def prepare(plan, part, inputs):
    tracks = []
    for number, song in enumerate(plan["songs"], 1):
        if set(song["parts"]) != set(plan["parts"]):
            raise ValueError(f"part list differs on song {number}")
        entry = song["parts"][part]
        if isinstance(entry, str):
            entry = {"file": entry}
        label = f"{number:02d}  {song['title']}"
        if entry.get("note"):
            label += "  ·  " + entry["note"]
        selected = []
        for spec in entry.get("sources", [entry]):
            doc, digest, nums = inputs.read(spec)
            for n in nums:
                selected.append((doc, n - 1, digest))
        if not selected:
            raise ValueError(f"missing {part} on song {number}")
        tracks.append((label, song.get("version", ""), selected))
    return tracks


def label_page(pg, font, left, right):
    if any(ch in "\r\n" or not font.has_glyph(ord(ch)) for ch in left + right):
        raise ValueError(f"unsupported header character in {left} {right}")
    size = min(10, 505 / font.text_length(left + "    " + right, fontsize=1))
    if size < 7:
        raise ValueError(f"shorten header {left}")
    pg.insert_font(fontname="PacketLabel", fontbuffer=font.buffer)
    for x, txt in [
        (32, left),
        (pg.rect.width - 32 - font.text_length(right, fontsize=size), right),
    ]:
        pg.insert_text(
            (x, 19),
            txt,
            fontsize=size,
            fontname="PacketLabel",
            color=(0.12, 0.15, 0.20),
        )
    pg.draw_line((32, 25), (pg.rect.width - 32, 25), width=0.5, color=(0.5, 0.54, 0.58))


def build(plan, part, inputs, out, font):
    title = plan["event"] + "  /  " + part
    dest = out / (filename(plan["event"]) + "_" + filename(part) + ".pdf")
    if dest.exists():
        raise ValueError("output filename collision")
    tracks = prepare(plan, part, inputs)
    total = sum(len(t[2]) for t in tracks)
    toc = []
    manifest = []
    with pdf.open() as d:
        for label, version, selected in tracks:
            toc.append([1, label, len(d) + 1])
            for doc, num, digest in selected:
                source = doc[num]
                if (
                    source.rotation
                    or next(source.annots(), None)
                    or source.first_widget
                ):
                    raise ValueError(
                        f"normalize rotation or bake annotations on a staging copy of {Path(doc.name).name} p{num + 1}"
                    )
                pg = d.new_page(width=595.276, height=841.89)
                pg.show_pdf_page(
                    pdf.Rect(0, 26, pg.rect.width, pg.rect.height), doc, num
                )
                label_page(pg, font, title + "    ·    " + label, f"{len(d)} / {total}")
                manifest.append(
                    dict(
                        song=label,
                        version=version,
                        page=len(d),
                        source_page=num + 1,
                        sha256=digest,
                    )
                )
        d.set_toc(toc)
        d.set_metadata({"title": title})
        d.subset_fonts()
        d.save(dest, garbage=4, deflate=True)
    previews = out.parent / "review" / dest.stem
    previews.mkdir(parents=True)
    with pdf.open(dest) as check:
        if check.get_toc() != toc or len(check) != total:
            raise ValueError("bookmark verification failed")
        for j, pg in enumerate(check, 1):
            thumb = pg.get_pixmap(matrix=pdf.Matrix(0.8, 0.8), colorspace=pdf.csGRAY)
            if min(thumb.samples[round(29 * 0.8) * thumb.stride :]) > 205:
                raise ValueError(f"apparently blank page {dest.name} {j}")
            thumb.save(previews / f"{j:03d}.png")
    return dict(
        file=dest.name, sha256=sha(dest), bytes=dest.stat().st_size, pages=manifest
    )


def execute(path, output):
    plan = json.loads(path.read_text(encoding="utf-8"))
    if (
        not plan["parts"]
        or not plan["songs"]
        or len(set(plan["parts"])) != len(plan["parts"])
    ):
        raise ValueError("provide a nonempty set list and distinct parts")
    if output.exists():
        raise FileExistsError(output)
    font = pdf.Font("cjk")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp, ExitStack() as stack:
        work = Path(tmp) / "run"
        send = work / "send"
        send.mkdir(parents=True)
        inputs = Inputs(path.parent, stack)
        result = [build(plan, part, inputs, send, font) for part in plan["parts"]]
        (work / "review" / "manifest.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        work.rename(output)
    for row in result:
        print(row["file"], len(row["pages"]), row["bytes"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    execute(args.plan, args.output)
