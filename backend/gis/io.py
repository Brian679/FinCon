"""Reading and writing GIS files: GeoJSON, KML and zipped ESRI Shapefiles (import); GeoJSON, KML and CSV (export)."""
import csv
import io
import json
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from django.core.exceptions import ValidationError

from . import geometry

MAX_FEATURES = 5000
_NAME_KEYS = ("name", "NAME", "Name", "title", "TITLE", "label", "LABEL", "WARD_NAME", "ward_name", "id", "ID")
_WARD_KEYS = ("ward", "WARD", "Ward", "WARD_NO", "ward_no", "WARDNO", "WARD_NUMBE")


def _name(props):
    for k in _NAME_KEYS:
        if props.get(k) not in (None, ""):
            return str(props[k])[:200]
    return ""


def _ward(props):
    for k in _WARD_KEYS:
        try:
            n = int(float(props.get(k)))
            if 0 < n < 1000:
                return n
        except (TypeError, ValueError):
            continue
    return None


def _jsonable(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def _feature(geom, props):
    g = geometry.clean(geom)
    props = {str(k): _jsonable(v) for k, v in (props or {}).items()}
    return {"geometry": g, "properties": props, "name": _name(props), "ward": _ward(props)}


def read_geojson(data):
    try:
        doc = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
    except (ValueError, UnicodeDecodeError):
        raise ValidationError("The file is not valid GeoJSON.")
    if doc.get("type") == "FeatureCollection":
        feats = doc.get("features") or []
    elif doc.get("type") == "Feature":
        feats = [doc]
    else:
        feats = [{"geometry": doc, "properties": {}}]
    return [_feature(f.get("geometry"), f.get("properties")) for f in feats if f.get("geometry")]


def _kml_coords(text):
    out = []
    for tup in (text or "").split():
        parts = tup.split(",")
        if len(parts) >= 2:
            out.append([float(parts[0]), float(parts[1])])
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _kml_geoms(el):
    """GeoJSON geometries inside a KML element (Point, LineString, Polygon, MultiGeometry)."""
    out = []
    for child in el.iter():
        t = _local(child.tag)
        if t == "Point":
            c = next((x for x in child.iter() if _local(x.tag) == "coordinates"), None)
            pts = _kml_coords(c.text if c is not None else "")
            if pts:
                out.append({"type": "Point", "coordinates": pts[0]})
        elif t == "LineString":
            c = next((x for x in child.iter() if _local(x.tag) == "coordinates"), None)
            out.append({"type": "LineString", "coordinates": _kml_coords(c.text if c is not None else "")})
        elif t == "Polygon":
            rings = []
            for b in child:
                if _local(b.tag) in ("outerBoundaryIs", "innerBoundaryIs"):
                    c = next((x for x in b.iter() if _local(x.tag) == "coordinates"), None)
                    ring = _kml_coords(c.text if c is not None else "")
                    if _local(b.tag) == "outerBoundaryIs":
                        rings.insert(0, ring)
                    else:
                        rings.append(ring)
            out.append({"type": "Polygon", "coordinates": rings})
    return out


def read_kml(data):
    if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data:
        raise ValidationError("The KML file could not be read.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ValidationError("The file is not valid KML.")
    out = []
    for pm in root.iter():
        if _local(pm.tag) != "Placemark":
            continue
        props = {}
        for child in pm:
            t = _local(child.tag)
            if t in ("name", "description") and child.text:
                props[t] = child.text.strip()
            elif t == "ExtendedData":
                for d in child.iter():
                    if _local(d.tag) in ("Data", "SimpleData") and d.get("name"):
                        v = d.text if _local(d.tag) == "SimpleData" else next((x.text for x in d if _local(x.tag) == "value"), None)
                        props[d.get("name")] = (v or "").strip()
        geoms = _kml_geoms(pm)
        if not geoms:
            continue
        if len(geoms) == 1:
            g = geoms[0]
        else:
            kinds = {g["type"] for g in geoms}
            if kinds == {"Polygon"}:
                g = {"type": "MultiPolygon", "coordinates": [x["coordinates"] for x in geoms]}
            elif kinds == {"LineString"}:
                g = {"type": "MultiLineString", "coordinates": [x["coordinates"] for x in geoms]}
            else:
                g = geoms[0]
        out.append(_feature(g, props))
    return out


def read_shapefile_zip(data):
    import shapefile

    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValidationError("The file is not a zip file.")
    names = {n.lower(): n for n in z.namelist() if not n.startswith("__MACOSX")}
    shp = next((n for n in names if n.endswith(".shp")), None)
    if not shp:
        raise ValidationError("The zip file has no .shp file.")
    base = shp[:-4]
    if base + ".dbf" not in names:
        raise ValidationError("The zip file needs the .dbf file that goes with the .shp file.")
    if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
        raise ValidationError("The shapefile is too large.")
    prj = z.read(names[base + ".prj"]).decode("latin-1") if base + ".prj" in names else ""
    if "PROJCS" in prj:
        raise ValidationError("The shapefile uses a projected coordinate system. Save it in WGS 84 (EPSG:4326) and try again.")
    try:
        r = shapefile.Reader(shp=io.BytesIO(z.read(names[shp])), dbf=io.BytesIO(z.read(names[base + ".dbf"])),
                             shx=io.BytesIO(z.read(names[base + ".shx"])) if base + ".shx" in names else None)
        out = []
        for sr in r.iterShapeRecords():
            gi = sr.shape.__geo_interface__
            if gi.get("type") in (None, "Null") or not gi.get("coordinates"):
                continue
            out.append(_feature(dict(gi), sr.record.as_dict()))
            if len(out) > MAX_FEATURES:
                break
        return out
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("The shapefile could not be read.")


def read_upload(f):
    """Features from an uploaded file, by extension."""
    name = (f.name or "").lower()
    if f.size > 50 * 1024 * 1024:
        raise ValidationError("The file is larger than 50 MB.")
    data = f.read()
    if name.endswith((".geojson", ".json")):
        feats = read_geojson(data)
    elif name.endswith(".kml"):
        feats = read_kml(data)
    elif name.endswith(".kmz"):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            kml = next(n for n in z.namelist() if n.lower().endswith(".kml"))
        except (zipfile.BadZipFile, StopIteration):
            raise ValidationError("The KMZ file has no KML inside.")
        feats = read_kml(z.read(kml))
    elif name.endswith(".zip"):
        feats = read_shapefile_zip(data)
    else:
        raise ValidationError("Use a GeoJSON, KML, KMZ or zipped Shapefile (.zip).")
    if not feats:
        raise ValidationError("No features were found in the file.")
    if len(feats) > MAX_FEATURES:
        raise ValidationError(f"The file has more than {MAX_FEATURES} features.")
    return feats


def to_geojson(layer, features):
    return json.dumps({"type": "FeatureCollection", "name": layer.name, "features": [f.as_geojson() for f in features]})


def _kml_geom(g):
    def coords(pts):
        return " ".join(f"{p[0]},{p[1]}" for p in pts)

    t, c = g["type"], g["coordinates"]
    if t == "Point":
        return f"<Point><coordinates>{coords([c])}</coordinates></Point>"
    if t == "LineString":
        return f"<LineString><coordinates>{coords(c)}</coordinates></LineString>"
    if t == "Polygon":
        inner = "".join(f"<innerBoundaryIs><LinearRing><coordinates>{coords(h)}</coordinates></LinearRing></innerBoundaryIs>" for h in c[1:])
        return f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{coords(c[0])}</coordinates></LinearRing></outerBoundaryIs>{inner}</Polygon>"
    part = {"MultiPoint": "Point", "MultiLineString": "LineString", "MultiPolygon": "Polygon"}[t]
    return "<MultiGeometry>" + "".join(_kml_geom({"type": part, "coordinates": x}) for x in c) + "</MultiGeometry>"


def to_kml(layer, features):
    col = layer.colour.lstrip("#")
    abgr = f"ff{col[4:6]}{col[2:4]}{col[0:2]}" if len(col) == 6 else "ff907641"
    marks = []
    for f in features:
        data = "".join(f'<Data name="{escape(str(k))}"><value>{escape(str(v))}</value></Data>' for k, v in f.as_geojson()["properties"].items() if v not in (None, ""))
        marks.append(f"<Placemark><name>{escape(f.name)}</name><styleUrl>#s</styleUrl><ExtendedData>{data}</ExtendedData>{_kml_geom(f.geometry)}</Placemark>")
    return ('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            f"<name>{escape(layer.name)}</name><Style id=\"s\"><LineStyle><color>{abgr}</color><width>2</width></LineStyle>"
            f"<PolyStyle><color>66{abgr[2:]}</color></PolyStyle></Style>{''.join(marks)}</Document></kml>")


def to_csv(layer, features):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Ward", "Type", "Area (ha)", "Length / perimeter (km)", "Centre latitude", "Centre longitude", "Geometry (GeoJSON)"])
    for f in features:
        lat, lng = geometry.centre(f.geometry)
        w.writerow([f.name, f.ward or "", f.geometry["type"], f.area_ha or "", f.length_km or "", f"{lat:.6f}", f"{lng:.6f}", json.dumps(f.geometry)])
    return buf.getvalue()
