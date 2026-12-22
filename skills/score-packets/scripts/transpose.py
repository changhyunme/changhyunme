#!/usr/bin/env python3
"""Transpose an entire concert-pitch MusicXML score to written pitch, then check the saved notes."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfileobj
from defusedxml import ElementTree as xml
from music21 import converter, harmony, interval, note, key


def events(part, shift=0):
    result = []
    for e in part.recurse().notesAndRests:
        if isinstance(e, note.Unpitched):
            raise ValueError("separate unpitched percussion first")
        at = e.getOffsetInHierarchy(part)
        if isinstance(e, harmony.NoChord):
            result.append((at, "no-chord"))
        elif isinstance(e, harmony.ChordSymbol):
            result.append(
                (
                    at,
                    "symbol",
                    e.chordKind,
                    (e.root().pitchClass + shift) % 12,
                    (e.bass().pitchClass + shift) % 12,
                )
            )
        else:
            pitches = tuple(sorted(p.ps + shift for p in e.pitches))
            result.append(
                (
                    at,
                    "event",
                    e.duration.quarterLength,
                    pitches,
                    tuple(lyric.text for lyric in e.lyrics),
                )
            )
    return sorted(result, key=str)


def keys(part, iv=None):
    return [
        (ks.getOffsetInHierarchy(part), (ks.transpose(iv) if iv else ks).sharps)
        for ks in part.recurse().getElementsByClass(key.KeySignature)
    ]


def transpose(source, target, distance):
    if target.suffix.lower() not in (".xml", ".musicxml"):
        raise ValueError("use a .musicxml output")
    tree = xml.parse(source)
    if tree.getroot().tag != "score-partwise":
        raise ValueError("provide uncompressed partwise MusicXML")
    if tree.find(".//transpose") is not None:
        raise ValueError(
            "check existing instrument transposition; export in concert pitch first"
        )
    if tree.find(".//unpitched") is not None:
        raise ValueError("remove unpitched staves first")
    score = converter.parseFile(
        str(source.resolve()), format="musicxml", forceSource=True
    )
    iv = interval.Interval(distance)
    expected = [(events(p, iv.semitones), keys(p, iv)) for p in score.parts]
    if not expected or not any(e for e, k in expected):
        raise ValueError("no score events")
    written = score.transpose(iv)
    with TemporaryDirectory(dir=target.parent) as tmp:
        file = written.write("musicxml", fp=Path(tmp) / "written.musicxml")
        check = converter.parseFile(str(file), forceSource=True)
        if len(check.parts) != len(expected):
            raise ValueError("part count changed")
        for n, (part, (ev, ks)) in enumerate(zip(check.parts, expected), 1):
            if events(part) != ev or keys(part) != ks:
                raise ValueError(
                    f"round-trip mismatch in part {n}; inspect voicing, lyrics, chords, rhythms and keys"
                )
        with Path(file).open("rb") as src, target.open("xb") as dest:
            copyfileobj(src, dest)
    print(
        len(expected),
        "parts,",
        sum(len(e) for e, k in expected),
        "verified events,",
        distance,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument(
        "--interval", required=True, help="e.g. M2 for concert pitch to written B-flat"
    )
    args = parser.parse_args()
    transpose(args.source, args.target, args.interval)
