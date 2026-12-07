"""Plain-Python GeoJSON helpers: checking geometry, area, length and point-in-polygon (WGS84, longitude first)."""
from math import asin, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError

R = 6378137.0          # metres, as used by web maps
TYPES = {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}
KIND = {"Point": "point", "MultiPoint": "point", "LineString": "line", "MultiLineString": "line",
        "Polygon": "polygon", "MultiPolygon": "polygon"}


def _pos(p):
    if not isinstance(p, (list, tuple)) or len(p) < 2:
        raise ValidationError("A position must be [longitude, latitude].")
    lng, lat = float(p[0]), float(p[1])
    if not (-180 <= lng <= 180 and -90 <= lat <= 90):
        raise ValidationError("A position is outside the world's longitude/latitude range.")
    return [round(lng, 7), round(lat, 7)]


def _ring(r):
    pts = [_pos(p) for p in r]
    if len(pts) < 3:
        raise ValidationError("An area needs at least three corners.")
    if pts[0] != pts[-1]:
        pts.append(list(pts[0]))
    if len(pts) < 4:
        raise ValidationError("An area needs at least three corners.")
    return pts


def _line(line):
    pts = [_pos(p) for p in line]
    if len(pts) < 2:
        raise ValidationError("A line needs at least two points.")
    return pts


def clean(g):
    """Checked GeoJSON geometry (rings closed, coordinates rounded to ~1 cm) or ValidationError."""
    if not isinstance(g, dict) or g.get("type") not in TYPES:
        raise ValidationError("Unsupported geometry: use a point, line or area.")
    t, c = g["type"], g.get("coordinates")
    try:
        if t == "Point":
            c = _pos(c)
        elif t == "MultiPoint":
            c = [_pos(p) for p in c]
        elif t == "LineString":
            c = _line(c)
        elif t == "MultiLineString":
            c = [_line(x) for x in c]
        elif t == "Polygon":
            c = [_ring(x) for x in c]
        else:
            c = [[_ring(x) for x in poly] for poly in c]
    except (TypeError, ValueError):
        raise ValidationError("The geometry's coordinates could not be read.")
    if not c:
        raise ValidationError("The geometry is empty.")
    return {"type": t, "coordinates": c}


def kind(g):
    return KIND.get((g or {}).get("type"))


def _ring_area(ring):
    """Area in m² of a ring on the sphere (Chamberlain & Duquette)."""
    total = 0.0
    for (x1, y1), (x2, y2) in zip([p[:2] for p in ring], [p[:2] for p in ring[1:]]):
        total += radians(x2 - x1) * (2 + sin(radians(y1)) + sin(radians(y2)))
    return abs(total * R * R / 2.0)


def _polys(g):
    if g["type"] == "Polygon":
        return [g["coordinates"]]
    if g["type"] == "MultiPolygon":
        return g["coordinates"]
    return []


def area_ha(g):
    m2 = sum(_ring_area(p[0]) - sum(_ring_area(h) for h in p[1:]) for p in _polys(g))
    return m2 / 10000.0


def _seg_km(a, b):
    h = sin(radians(b[1] - a[1]) / 2) ** 2 + cos(radians(a[1])) * cos(radians(b[1])) * sin(radians(b[0] - a[0]) / 2) ** 2
    return 2 * R * asin(sqrt(min(1.0, h))) / 1000.0


def _path_km(pts):
    return sum(_seg_km(a, b) for a, b in zip(pts, pts[1:]))


def length_km(g):
    """Length of lines; for areas, the perimeter."""
    t = g["type"]
    if t == "LineString":
        return _path_km(g["coordinates"])
    if t == "MultiLineString":
        return sum(_path_km(x) for x in g["coordinates"])
    return sum(_path_km(p[0]) for p in _polys(g))


def _in_ring(lng, lat, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip([p[:2] for p in ring], [p[:2] for p in ring[1:]]):
        if (y1 > lat) != (y2 > lat) and lng < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def contains(g, lat, lng):
    """True when (lat, lng) lies inside the area (holes excluded)."""
    for p in _polys(g):
        if _in_ring(lng, lat, p[0]) and not any(_in_ring(lng, lat, h) for h in p[1:]):
            return True
    return False


def _all_positions(g):
    c, t = g["coordinates"], g["type"]
    if t == "Point":
        return [c]
    if t in ("MultiPoint", "LineString"):
        return c
    if t in ("MultiLineString", "Polygon"):
        return [p for x in c for p in x]
    return [p for poly in c for ring in poly for p in ring]


def bbox(g):
    pts = _all_positions(g)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def centre(g):
    """(lat, lng) of the middle of the bounding box."""
    w, s, e, n = bbox(g)
    return (s + n) / 2, (w + e) / 2
