#!/usr/bin/env python3
"""Read-only score discovery and staging. Search output is one JSON object per line."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def safe(path):
    if (
        not path
        or any(t in ("", ".", "..") for t in path.split("/"))
        or any(c in path for c in "\\:\0\r\n")
    ):
        raise ValueError("expected a relative share path without traversal or a URL")
    return path


def normalize(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class WebDAV:
    def __init__(self, root):
        url = urlsplit(root)
        if (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "use a WebDAV collection URL without credentials, query or fragment"
            )
        if url.scheme == "http" and url.hostname not in (
            "127.0.0.1",
            "::1",
            "localhost",
        ):
            raise ValueError("use HTTPS or an OS-mounted share")
        self.url = url
        self.path = unquote(url.path).rstrip("/") + "/"
        self.client = build_opener(NoRedirect)
        self.headers = {}
        user = os.getenv("SCORE_DAV_USER")
        if user:
            token = base64.b64encode(
                (user + ":" + os.environ["SCORE_DAV_PASSWORD"]).encode()
            ).decode()
            self.headers["Authorization"] = "Basic " + token

    def address(self, rel):
        return self.url._replace(path=quote(self.path + rel, safe="/")).geturl()

    def open(self, rel):
        return self.client.open(
            Request(self.address(safe(rel)), headers=self.headers), timeout=60
        )

    def children(self, rel):
        from defusedxml.ElementTree import parse

        folder = self.address(safe(rel) + "/" if rel else "")
        headers = {
            **self.headers,
            "Depth": "1",
            "Content-Type": "application/xml; charset=utf-8",
        }
        body = b'<propfind xmlns="DAV:"><prop><resourcetype/></prop></propfind>'
        req = Request(folder, data=body, method="PROPFIND", headers=headers)
        with self.client.open(req, timeout=60) as resp:
            doc = parse(resp)
        prefix = unquote(urlsplit(folder).path)
        for node in doc.findall("{DAV:}response"):
            href = node.findtext("{DAV:}href")
            if not href:
                continue
            child = urlsplit(urljoin(folder, href))
            path = unquote(child.path).rstrip("/")
            if (child.scheme, child.netloc) != (
                self.url.scheme,
                self.url.netloc,
            ) or not path.startswith(prefix):
                continue
            name = path[len(prefix) :]
            if not name or "/" in name:
                continue
            for prop in node.findall("{DAV:}propstat"):
                if " 200 " in (prop.findtext("{DAV:}status", "") + " "):
                    yield safe(name), prop.find(".//{DAV:}collection") is not None
                    break


class SMB:
    def __init__(self, root):
        import smbclient

        url = urlsplit(root)
        if not url.hostname or url.username is not None or url.query or url.fragment:
            raise ValueError("use smb://host/share[/folder] without credentials")
        path = safe(unquote(url.path.strip("/")))
        self.root = "\\\\" + safe(url.hostname) + "\\" + path.replace("/", "\\")
        self.port = url.port or 445
        user = os.getenv("SCORE_SMB_USER")
        self.client = smbclient
        smbclient.register_session(
            url.hostname,
            username=user,
            password=os.environ["SCORE_SMB_PASSWORD"] if user else None,
            port=self.port,
            connection_timeout=20,
        )

    def path(self, rel):
        return self.root + "\\" + safe(rel).replace("/", "\\") if rel else self.root

    def open(self, rel):
        return self.client.open_file(self.path(safe(rel)), mode="rb", port=self.port)

    def children(self, rel):
        for entry in self.client.scandir(self.path(rel), port=self.port):
            if not entry.is_symlink():
                yield safe(entry.name), entry.is_dir(follow_symlinks=False)


class Mounted:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise NotADirectoryError(self.root)

    def path(self, rel):
        p = (self.root / safe(rel)).resolve(strict=True)
        if not p.is_relative_to(self.root):
            raise ValueError("outside share")
        return p

    def open(self, rel):
        return self.path(rel).open("rb")

    def children(self, rel):
        for entry in (self.path(rel) if rel else self.root).iterdir():
            if not entry.is_symlink() and (entry.is_file() or entry.is_dir()):
                yield safe(entry.name), entry.is_dir()


def connect(root):
    if root.startswith("smb://"):
        return SMB(root)
    if root.startswith(("https://", "http://")):
        return WebDAV(root)
    if "://" in root:
        raise ValueError("expected local path, smb:// or HTTPS WebDAV")
    return Mounted(root)


def walk(share, folder, depth):
    stack = [(folder, depth)]
    while stack:
        prefix, levels = stack.pop()
        for name, sub in share.children(prefix):
            if name.startswith(".") or name in ("#recycle", "@eaDir"):
                continue
            rel = "/".join(filter(None, (prefix, name)))
            if sub:
                if levels > 0:
                    stack.append((rel, levels - 1))
            elif name.lower().endswith(
                (
                    ".pdf",
                    ".mscz",
                    ".musicxml",
                    ".xml",
                    ".mxl",
                    ".ly",
                    ".svg",
                    ".jpg",
                    ".png",
                    ".tif",
                    ".tiff",
                )
            ):
                yield {"path": rel}


def catalog(file):
    if file.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        db = sqlite3.connect(file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.row_factory = sqlite3.Row
            for row in db.execute("SELECT * FROM files"):
                yield dict(row)
        finally:
            db.close()
    else:
        with file.open(encoding="utf-8-sig") as src:
            for line in src:
                if line.strip():
                    yield json.loads(line)


def matches(rows, terms):
    needles = [normalize(q) for q in terms]
    if "" in needles:
        raise ValueError("empty search term")
    for row in rows:
        hay = normalize(
            " ".join(
                str(row.get(k, ""))
                for k in (
                    "title",
                    "path",
                    "version",
                    "part",
                    "family",
                    "groups",
                    "groups_text",
                    "aliases",
                    "source_paths",
                    "composer_hint",
                    "also_from",
                )
            )
        )
        if all(q in hay for q in needles):
            yield {
                k: row[k]
                for k in ("title", "version", "part", "pages", "path", "sha256")
                if k in row
            }


def fetch(share, rel, dest, expected=None):
    digest = hashlib.sha256()
    with (
        share.open(safe(rel)) as src,
        tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp,
    ):
        tmp_path = Path(tmp.name)
        try:
            while chunk := src.read(1024**2):
                digest.update(chunk)
                tmp.write(chunk)
            if not tmp.tell() or (expected and digest.hexdigest() != expected.lower()):
                raise ValueError("empty download or SHA-256 mismatch")
            tmp.close()
            # Publish only complete downloads and never replace an existing file.
            os.link(tmp_path, dest)
        finally:
            tmp_path.unlink(missing_ok=True)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("search")
    find.add_argument("index", type=Path)
    find.add_argument("terms", nargs="+")
    ls = sub.add_parser("walk")
    ls.add_argument("terms", nargs="*")
    ls.add_argument("--folder", default="")
    ls.add_argument("--depth", type=int, default=4)
    get = sub.add_parser("fetch")
    get.add_argument("path")
    get.add_argument("destination", type=Path)
    get.add_argument("--sha256")
    for command in (ls, get):
        command.add_argument("--root", default=os.getenv("SCORE_ROOT"))
    args = parser.parse_args()
    if args.command == "search":
        rows = catalog(args.index)
    else:
        if not args.root:
            parser.error("set SCORE_ROOT or --root")
        share = connect(args.root)
        if args.command == "fetch":
            print(fetch(share, args.path, args.destination, args.sha256))
            return
        rows = walk(share, args.folder, args.depth)
    for row in matches(rows, args.terms):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
