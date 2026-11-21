"""Preview and correct subtitle timing with one offset or two sync points."""

import argparse
import re
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


SRT = r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9],[0-9]{3}"
VTT = r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}"


def parse_time(token):
    if not re.fullmatch(f"(?:{SRT}|{VTT})", token):
        raise ValueError(f"invalid timestamp {token!r}")
    fields = token.replace(",", ".").split(":")
    seconds, ms = fields[-1].split(".")
    minutes = int(fields[-2])
    hours = int(fields[0]) if len(fields) == 3 else 0
    return ((hours * 60 + minutes) * 60 + int(seconds)) * 1000 + int(ms)


def timecode(ms, *, vtt=False, short=False):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    separator = "." if vtt else ","
    prefix = "" if short and vtt and not hours else f"{hours:02}:"
    return f"{prefix}{minutes:02}:{seconds:02}{separator}{ms:03}"


@dataclass(frozen=True)
class Sync:
    source: int = 0
    target: int = 0
    scale: Fraction = Fraction(1)

    @classmethod
    def anchors(cls, pairs):
        (a, b), (c, d) = pairs
        if a >= c or b >= d:
            raise ValueError("source and target anchors must both increase")
        return cls(a, b, Fraction(d - b, c - a))

    def __call__(self, value):
        return round(self.target + (value - self.source) * self.scale)


@dataclass(frozen=True)
class Change:
    line: int
    before: str
    after: str
    overlaps: bool


def transform(text, sync):
    """Parse by blocks so timing-like text in dialogue and notes stays intact."""
    marker = "\ufeff" if text.startswith("\ufeff") else ""
    lines = text[len(marker):].splitlines(keepends=True)
    vtt = bool(lines and re.fullmatch(r"WEBVTT(?:[ \t].*)?", lines[0].rstrip("\r\n")))
    stamp = VTT if vtt else SRT
    timing = re.compile(rf"([ \t]*)({stamp})([ \t]+-->[ \t]+)({stamp})([ \t].*)?")
    changes = []
    latest_end = 0
    pos = 0
    while pos < len(lines):
        if not lines[pos].strip():
            pos += 1
            continue
        first = pos
        while pos < len(lines) and lines[pos].strip():
            pos += 1
        header = lines[first].strip()
        if vtt and first == 0:
            if any("-->" in line or "X-TIMESTAMP-MAP" in line for line in lines[first:pos]):
                raise ValueError("expected a plain WebVTT header followed by an empty line")
            continue
        if vtt and (header in {"STYLE", "REGION"} or re.match(r"NOTE(?:\s|$)", header)):
            continue
        index = first + int("-->" not in header)
        if index >= pos:
            raise ValueError(f"line {first + 1}: missing timing line")
        old = lines[index].rstrip("\r\n")
        match = timing.fullmatch(old)
        if not match:
            raise ValueError(f"line {index + 1}: invalid timing line")
        # Never silently leave a second cue or karaoke tag out of sync.
        for n in range(index + 1, pos):
            content = lines[n].rstrip("\r\n")
            if timing.fullmatch(content):
                raise ValueError(f"line {n + 1}: expected a blank line between cues")
            if vtt and re.search(rf"<{VTT}>", content):
                raise ValueError(f"line {n + 1}: inline timestamps are unsupported")
        prefix, left, arrow, right, settings = match.groups()
        start, end = sync(parse_time(left)), sync(parse_time(right))
        if start < 0:
            raise ValueError(f"line {index + 1}: negative start after correction")
        if end <= start:
            raise ValueError(f"line {index + 1}: non-positive duration")
        new = (prefix + timecode(start, vtt=vtt, short=left.count(":") == 1)
               + arrow + timecode(end, vtt=vtt, short=right.count(":") == 1)
               + (settings or ""))
        lines[index] = new + lines[index][len(old):]
        changes.append(Change(index + 1, old, new, start < latest_end))
        latest_end = max(latest_end, end)
    if not changes:
        raise ValueError("no cues found")
    return marker + "".join(lines), changes


def anchor_pair(value):
    parts = value.split("=")
    if len(parts) != 2:
        raise ValueError("anchor notation: OLD=NEW")
    return tuple(parse_time(token) for token in parts)


def nonnegative(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("expected a non-negative count")
    return n


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--offset-ms", type=int, help="positive for later subtitles")
    group.add_argument("--anchors", nargs=2, metavar=("OLD1=NEW1", "OLD2=NEW2"),
                       help="two corresponding pairs, e.g. 00:02.000=00:02.400")
    parser.add_argument("--preview", type=nonnegative, default=3, help="timing lines to display")
    parser.add_argument("-o", "--output", type=Path, help="write a new file after validation")
    args = parser.parse_args(argv)
    try:
        sync = (Sync.anchors([anchor_pair(p) for p in args.anchors]) if args.anchors
                else Sync(target=args.offset_ms))
        original = args.input.read_bytes().decode("utf-8")
        corrected, changes = transform(original, sync)
        print(f"cues: {len(changes)} | overlaps or out of order: {sum(c.overlaps for c in changes)}")
        for change in changes[:args.preview]:
            print(f"  L{change.line}  {change.before.strip()}")
            print(f"   ->  {change.after.strip()}")
        if args.output:
            with args.output.open("xb") as out:
                out.write(corrected.encode("utf-8"))
            print(f"saved {args.output}")
        else:
            print("preview only")
    except (OSError, ValueError) as exc:
        print(f"subshift: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
