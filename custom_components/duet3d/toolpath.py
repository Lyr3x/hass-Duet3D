"""G-code -> compact toolpath for the digital twin of the card.

Only extruding moves are kept, grouped in polylines (consecutive extrusions
without travel), each one tagged with the byte offset of its first move in
the file: comparing it with job.filePosition tells exactly what is printed.

Binary format (little endian), served gzip-compressed:
    uint32  header length N
    N bytes header (JSON, utf-8), then zero padding to a multiple of 4
    uint32[paths + 1]   index of the first vertex of each path (+ total)
    uint32[paths]       file byte offset where each path starts
    uint16[vertices*3]  x, y, z  as (value - origin) / scale
Header: {"version", "file", "size", "scale", "origin": [x, y, z],
         "bounds": [[minx, miny, minz], [maxx, maxy, maxz]],
         "paths", "vertices", "layers": [[z, first_path], ...]}
"""
from __future__ import annotations

import array
import gzip
import json
import math
import re

FORMAT_VERSION = 1
SCALE = 0.01  # mm per unit: uint16 covers 655 mm
MAX_VERTICES = 600_000  # above this, small details are simplified
_WORD = re.compile(rb"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


class _Path:
    __slots__ = ("offset", "points")

    def __init__(self, offset, start):
        self.offset = offset
        self.points = [start]


def parse_gcode(data: bytes):
    """Return (paths, size): paths = [(offset, [(x, y, z), ...]), ...]."""
    x = y = z = e = 0.0
    absolute = True
    absolute_e = True
    paths: list[_Path] = []
    current: _Path | None = None
    offset = 0

    for raw in data.splitlines(keepends=True):
        line_offset = offset
        offset += len(raw)
        line = raw.split(b";", 1)[0].strip()
        if not line:
            continue
        head = line[:4].upper()
        if head.startswith((b"G0", b"G1", b"G2", b"G3")) and not head.startswith(
            (b"G10", b"G11", b"G17", b"G18", b"G19", b"G20", b"G21", b"G28", b"G29", b"G30", b"G31", b"G32")
        ):
            words = {k.upper(): float(v) for k, v in _WORD.findall(line[2:])}
            nx, ny, nz = x, y, z
            if absolute:
                nx = words.get(b"X", x)
                ny = words.get(b"Y", y)
                nz = words.get(b"Z", z)
            else:
                nx = x + words.get(b"X", 0.0)
                ny = y + words.get(b"Y", 0.0)
                nz = z + words.get(b"Z", 0.0)
            extruding = False
            if b"E" in words:
                de = words[b"E"] - e if absolute_e else words[b"E"]
                e = words[b"E"] if absolute_e else e + words[b"E"]
                extruding = de > 1e-6
            moved = nx != x or ny != y or nz != z
            if extruding and moved:
                if current is None or nz != z:
                    current = _Path(line_offset, (x, y, nz))
                    paths.append(current)
                current.points.append((nx, ny, nz))
            elif moved:
                current = None
            x, y, z = nx, ny, nz
        elif head.startswith(b"G90"):
            absolute = True
            absolute_e = True
        elif head.startswith(b"G91"):
            absolute = False
            absolute_e = False
        elif head.startswith(b"M82"):
            absolute_e = True
        elif head.startswith(b"M83"):
            absolute_e = False
        elif head.startswith(b"G92"):
            words = {k.upper(): float(v) for k, v in _WORD.findall(line[3:])}
            x = words.get(b"X", x)
            y = words.get(b"Y", y)
            z = words.get(b"Z", z)
            e = words.get(b"E", e)
            current = None
        elif head.startswith(b"G28"):
            current = None
    return [(p.offset, p.points) for p in paths if len(p.points) > 1], len(data)


def _simplify(points, tolerance):
    """Drop vertices closer than tolerance to the line of their neighbours."""
    if tolerance <= 0 or len(points) < 3:
        return points
    kept = [points[0]]
    for i in range(1, len(points) - 1):
        ax, ay, _ = kept[-1]
        bx, by, _ = points[i]
        cx, cy, _ = points[i + 1]
        dx, dy = cx - ax, cy - ay
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        distance = abs(dx * (ay - by) - dy * (ax - bx)) / length
        if distance > tolerance:
            kept.append(points[i])
    kept.append(points[-1])
    return kept


MAX_PROFILE_ROWS = 120


def front_profile(paths, rows=MAX_PROFILE_ROWS):
    """Front silhouette of the part: [[z, xmin, xmax], ...] (at most rows)."""
    by_z: dict[float, list[float]] = {}
    for _, points in paths:
        z = points[0][2]
        lo_hi = by_z.setdefault(z, [math.inf, -math.inf])
        for px, _, _ in points:
            if px < lo_hi[0]:
                lo_hi[0] = px
            if px > lo_hi[1]:
                lo_hi[1] = px
    layers = sorted(by_z.items())
    if len(layers) > rows:
        step = len(layers) / rows
        picked = [layers[int(i * step)] for i in range(rows)]
        if picked[-1] is not layers[-1]:
            picked[-1] = layers[-1]
        layers = picked
    return [[round(z, 2), round(lo, 1), round(hi, 1)] for z, (lo, hi) in layers]


def build_toolpath(data: bytes, file_name: str):
    """Parse G-code: return (gzip-compressed binary toolpath, front profile)."""
    paths, size = parse_gcode(data)

    tolerance = 0.0
    while True:
        simplified = [(o, _simplify(p, tolerance)) for o, p in paths]
        total = sum(len(p) for _, p in simplified)
        if total <= MAX_VERTICES or tolerance >= 0.5:
            break
        tolerance = 0.02 if tolerance == 0 else tolerance * 2
    paths = simplified

    if paths:
        xs = [pt[0] for _, p in paths for pt in p]
        ys = [pt[1] for _, p in paths for pt in p]
        zs = [pt[2] for _, p in paths for pt in p]
        lo = [min(xs), min(ys), min(zs)]
        hi = [max(xs), max(ys), max(zs)]
    else:
        lo, hi = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

    starts = array.array("I")
    offsets = array.array("I")
    verts = array.array("H")
    layers = []
    last_z = None
    count = 0
    for index, (offset, points) in enumerate(paths):
        z = points[0][2]
        if z != last_z:
            layers.append([round(z, 3), index])
            last_z = z
        starts.append(count)
        offsets.append(min(offset, 0xFFFFFFFF))
        for px, py, pz in points:
            verts.append(max(0, min(65535, round((px - lo[0]) / SCALE))))
            verts.append(max(0, min(65535, round((py - lo[1]) / SCALE))))
            verts.append(max(0, min(65535, round((pz - lo[2]) / SCALE))))
        count += len(points)
    starts.append(count)

    header = json.dumps(
        {
            "version": FORMAT_VERSION,
            "file": file_name,
            "size": size,
            "scale": SCALE,
            "origin": lo,
            "bounds": [lo, hi],
            "paths": len(paths),
            "vertices": count,
            "simplified": tolerance,
            "layers": layers,
        }
    ).encode()
    header += b" " * (-len(header) % 4)
    body = (
        array.array("I", [len(header)]).tobytes()
        + header
        + starts.tobytes()
        + offsets.tobytes()
        + verts.tobytes()
    )
    if array.array("I", [1]).tobytes()[0] != 1:  # big-endian host
        raise RuntimeError("Big-endian hosts are not supported")
    return gzip.compress(body, compresslevel=6), front_profile(paths)
