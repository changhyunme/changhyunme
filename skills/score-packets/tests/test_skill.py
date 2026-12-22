"""Offline acceptance checks using disposable scores and a loopback WebDAV server."""

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import quote
import pymupdf as pdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import source
import packets
import library


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_PROPFIND(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Depth") != "1":
            return self.send_error(400)
        folder = "/" + quote("연주 악보") + "/"
        prefix = folder + quote("관악") + "/"
        if self.path == folder:
            child = prefix
            kind = "<D:collection/>"
        elif self.path == prefix:
            child = prefix + quote("연습 #1.pdf")
            kind = ""
        else:
            return self.send_error(404)
        self.send_response(207)
        self.end_headers()
        self.wfile.write(
            f"""<D:multistatus xmlns:D="DAV:">
        <D:response><D:href>{self.path}</D:href></D:response>
        <D:response><D:href>{child}</D:href><D:propstat>
        <D:prop><D:resourcetype>{kind}</D:resourcetype></D:prop>
        <D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>
        </D:multistatus>""".encode()
        )

    def do_GET(self):
        if self.path != "/" + quote("연주 악보/관악/연습 #1.pdf"):
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"fixture")


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_dav(self):
        with (
            HTTPServer(("127.0.0.1", 0), Fixture) as server,
            patch.dict("os.environ", {"SCORE_DAV_USER": ""}),
        ):
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                share = source.connect(
                    f"http://127.0.0.1:{server.server_port}/연주 악보/"
                )
                rows = list(source.walk(share, "", 1))
                self.assertEqual(rows, [{"path": "관악/연습 #1.pdf"}])
                output = self.root / "download.pdf"
                with self.assertRaises(ValueError):
                    source.fetch(share, rows[0]["path"], output, "bad")
                self.assertFalse(output.exists())
                digest = hashlib.sha256(b"fixture").hexdigest()
                self.assertEqual(
                    source.fetch(share, rows[0]["path"], output, digest), digest
                )
                self.assertEqual(output.read_bytes(), b"fixture")
                with self.assertRaises(FileExistsError):
                    source.fetch(share, rows[0]["path"], output)
            finally:
                server.shutdown()
                thread.join()

    def test_scope(self):
        for path in ("../x", "x/../../a", "/x", "a\\b", "a://b"):
            with self.assertRaises(ValueError):
                source.safe(path)
        with self.assertRaises(ValueError):
            source.connect("https://user@example.invalid/scores")
        self.assertEqual(source.normalize("플 루트 Ⅱ"), source.normalize("플루트_II"))

    def test_library_and_packets(self):
        with pdf.open() as doc:
            for i in range(4):
                doc.new_page().insert_text((70, 100), f"source {i + 1}", fontsize=24)
            doc.save(self.root / "parts.pdf")
        item = dict(
            title="연습곡",
            version="실내악",
            part="바이올린",
            file="parts.pdf",
            pages=[1, 2],
        )
        lib = self.root / "library"
        plan = self.root / "plan.json"
        plan.write_text(
            json.dumps({"items": [item, item, dict(item, part="첼로", pages=[3, 4])]})
        )
        library.execute(plan, lib)
        rows = list(source.matches(source.catalog(lib / "catalog.jsonl"), ["연습 곡"]))
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            len(next(source.catalog(lib / "catalog.jsonl"))["also_from"]), 2
        )
        keys = [r["part"] for r in rows]
        parts = {r["part"]: {"file": r["path"], "sha256": r["sha256"]} for r in rows}
        details = {
            "event": "봄 공연",
            "parts": keys,
            "songs": [
                {"title": "연습곡", "parts": parts},
                {
                    "title": "앵콜",
                    "parts": {k: dict(v, pages=[2]) for k, v in parts.items()},
                },
            ],
        }
        plan = lib / "book.json"
        plan.write_text(json.dumps(details))
        packets.execute(plan, self.root / "out")
        for i, k in enumerate(keys):
            with pdf.open(self.root / "out/send" / f"봄 공연_{k}.pdf") as result:
                self.assertEqual([r[2] for r in result.get_toc()], [1, 3])
                self.assertEqual(len(result), 3)
                for p, n in zip(result, [1, 2, 2]):
                    self.assertIn(f"source {2 * i + n}", p.get_text())
                    self.assertIn(k, p.get_text())
        parts[keys[0]]["pages"] = [17]
        plan.write_text(json.dumps(details))
        with self.assertRaises(ValueError):
            packets.execute(plan, self.root / "failed")
        self.assertFalse((self.root / "failed").exists())

    def test_transposition(self):
        from music21 import stream, key, meter, harmony, note, converter
        from transpose import transpose

        score = stream.Score()
        for i in range(4):
            part = stream.Part()
            for num, tone in [(1, "E-"), (2, "F")]:
                m = stream.Measure(number=num)
                m.insert(0, key.Key(tone))
                if num == 1:
                    m.insert(0, meter.TimeSignature("6/8"))
                if i == 0:
                    m.insert(0, harmony.ChordSymbol("B-sus4/E-" if num == 1 else "F/A"))
                n = note.Note(tone + str(3 + i % 2), quarterLength=1.5)
                n.lyric = "꽃"
                m.append(n)
                m.append(note.Rest(quarterLength=1.5))
                part.append(m)
            score.insert(0, part)
        src = score.write("musicxml", fp=self.root / "original.musicxml")
        dest = self.root / "written.musicxml"
        transpose(src, dest, "M2")
        result = converter.parseFile(str(dest), forceSource=True)
        self.assertEqual(len(result.parts), 4)
        for p in result.parts:
            self.assertEqual(
                [k.sharps for k in p.recurse().getElementsByClass(key.KeySignature)],
                [-1, 1],
            )
            self.assertEqual(
                [n.name for n in p.recurse().getElementsByClass(note.Note)], ["F", "G"]
            )


if __name__ == "__main__":
    unittest.main()
