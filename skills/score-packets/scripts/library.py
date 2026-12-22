#!/usr/bin/env python3
"""Split reviewed page ranges and group exact PDF duplicates into a new local library."""

from contextlib import ExitStack
import argparse
import json
from pathlib import Path
import shutil
import tempfile
import pymupdf as pdf
from packets import Inputs, filename, sha


def execute(plan, out):
    groups = json.loads(plan.read_text(encoding="utf-8"))["items"]
    if not groups:
        raise ValueError("empty library plan")
    if out.exists():
        raise FileExistsError(out)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, ExitStack() as stack:
        work = Path(tmp) / "library"
        work.mkdir()
        inputs = Inputs(plan.parent, stack)
        rows = {}
        seen = {}
        for item in groups:
            title, version, part = [
                filename(item[k]) for k in ("title", "version", "part")
            ]
            doc, origin, nums = inputs.read(item)
            key = (origin, tuple(nums))
            where = dict(
                file=item["file"],
                source_pages=nums,
                source_hash=origin,
                title=title,
                version=version,
                part=part,
            )
            if key in seen:
                rows[seen[key]]["also_from"].append(where)
                continue
            tmpfile = Path(tmp) / "stage.pdf"
            if nums == list(range(1, len(doc) + 1)):
                shutil.copyfile(doc.name, tmpfile)
            else:
                with pdf.open() as selected:
                    for n in nums:
                        selected.insert_pdf(doc, from_page=n - 1, to_page=n - 1)
                    selected.save(tmpfile, garbage=4, deflate=True, no_new_id=True)
            digest = sha(tmpfile)
            seen[key] = digest
            if digest in rows:
                rows[digest]["also_from"].append(where)
                tmpfile.unlink()
                continue
            dest = work / title / version / (part + ".pdf")
            if dest.exists():
                dest = dest.with_name(f"{part} [{digest[:12]}].pdf")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                raise FileExistsError(dest)
            tmpfile.rename(dest)
            with pdf.open(dest) as check:
                if len(check) != len(nums):
                    raise ValueError("wrong output page count")
                for page in check:
                    page.get_pixmap(matrix=pdf.Matrix(0.3, 0.3))
            rows[digest] = dict(
                title=title,
                version=version,
                part=part,
                path=dest.relative_to(work).as_posix(),
                sha256=digest,
                pages=len(nums),
                also_from=[where],
            )
        with (work / "catalog.jsonl").open("w", encoding="utf-8") as index:
            for row in rows.values():
                print(json.dumps(row, ensure_ascii=False), file=index)
        (work / "AGENTS.md").write_text(
            "# 악보 검색\n\ncatalog.jsonl에서 title, version, part, also_from을 검색하세요. "
            "path는 이 폴더 기준 상대 경로이며 sha256으로 파일을 확인합니다. "
            "동일한 악보는 한 번만 저장하며 모든 출처와 1부터 시작하는 원본 쪽 번호는 also_from에 있습니다. "
            "서로 다른 편곡의 파트를 섞지 마세요.\n",
            encoding="utf-8",
        )
        work.rename(out)
    print(len(groups), "selections,", len(rows), "unique PDFs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    execute(a.plan, a.output)
