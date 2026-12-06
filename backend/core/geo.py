"""Locations on Google Maps: GPS positions of business centres, stands and field registers.

A position is stored as text, "latitude, longitude" in decimal degrees (e.g. "-20.1883, 32.6236").
Without a Google Maps API key the website shows Google's embedded map, one place at a time; with a key
(setting GOOGLE_MAPS_API_KEY) it shows every place as a pin on one interactive map.
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.urls import reverse

_GPS = re.compile(r"^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$")
# Zimbabwe, with a margin: catches latitude and longitude typed the wrong way round.
_BOUNDS = (-23.0, -15.0, 25.0, 34.0)


def parse_gps(text):
    """(latitude, longitude) from "lat, lng" text, or None."""
    m = _GPS.match(str(text or ""))
    if not m:
        return None
    lat, lng = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def validate_gps(value):
    if not value:
        return
    p = parse_gps(value)
    if p is None:
        raise ValidationError("Enter the position as latitude, longitude in decimal degrees, e.g. -20.1883, 32.6236.")
    lat, lng = p
    s, n, w, e = _BOUNDS
    if not (s <= lat <= n and w <= lng <= e):
        raise ValidationError("That position is outside Zimbabwe. Latitude comes first (e.g. -20.1883, 32.6236).")


def parse_route(text):
    """[(lat, lng), …] from text with one "lat, lng" per line (blank lines ignored)."""
    out = []
    for line in str(text or "").replace(";", "\n").splitlines():
        p = parse_gps(line)
        if p:
            out.append(p)
    return out


def validate_route(value):
    for n, line in enumerate(str(value or "").replace(";", "\n").splitlines(), 1):
        if not line.strip():
            continue
        try:
            if parse_gps(line) is None:
                raise ValidationError("x")
            validate_gps(line)
        except ValidationError:
            raise ValidationError(f"Line {n} is not a position in Zimbabwe. Enter one point per line as latitude, longitude, e.g. -20.1883, 32.6236.")


def line_km(points):
    """Length of a line through the points, in kilometres (great-circle)."""
    from math import asin, cos, radians, sin, sqrt

    total = 0.0
    for (a, b), (c, d) in zip(points, points[1:]):
        h = sin(radians(c - a) / 2) ** 2 + cos(radians(a)) * cos(radians(c)) * sin(radians(d - b) / 2) ** 2
        total += 2 * 6371.0 * asin(sqrt(h))
    return total


def midpoint(points):
    """The point half-way along the line (by distance)."""
    if len(points) < 2:
        return points[0]
    half, run = line_km(points) / 2, 0.0
    for p, q in zip(points, points[1:]):
        seg = line_km([p, q])
        if run + seg >= half and seg:
            t = (half - run) / seg
            return p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        run += seg
    return points[-1]


def route_link(points):
    """Opens the road in Google Maps as a route from the start, through the route points, to the end."""
    o, d = points[0], points[-1]
    url = f"https://www.google.com/maps/dir/?api=1&origin={o[0]:.6f},{o[1]:.6f}&destination={d[0]:.6f},{d[1]:.6f}"
    mid = points[1:-1][:9]
    if mid:
        url += "&waypoints=" + "%7C".join(f"{a:.6f},{b:.6f}" for a, b in mid)
    return url


def route_embed(points):
    o, d = points[0], points[-1]
    mid = points[1:-1][:9]
    key = api_key()
    if key:
        url = f"https://www.google.com/maps/embed/v1/directions?key={key}&origin={o[0]:.6f},{o[1]:.6f}&destination={d[0]:.6f},{d[1]:.6f}"
        if mid:
            url += "&waypoints=" + "%7C".join(f"{a:.6f},{b:.6f}" for a, b in mid)
        return url
    daddr = "+to:".join(f"{a:.6f},{b:.6f}" for a, b in list(mid) + [d])
    return f"https://maps.google.com/maps?saddr={o[0]:.6f},{o[1]:.6f}&daddr={daddr}&output=embed"


def fmt(lat, lng):
    return f"{lat:.6f}, {lng:.6f}"


def point(obj):
    """The object's position, or None."""
    gps = getattr(obj, "gps", None)
    if gps:
        return parse_gps(gps)
    lat, lng = getattr(obj, "latitude", None), getattr(obj, "longitude", None)
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    return None


def api_key():
    return getattr(settings, "GOOGLE_MAPS_API_KEY", "") or ""


def maps_link(lat, lng):
    """Opens the place in Google Maps (the Google Maps app on a phone)."""
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lng:.6f}"


def directions_link(lat, lng):
    return f"https://www.google.com/maps/dir/?api=1&destination={lat:.6f},{lng:.6f}"


def embed_url(lat, lng, zoom=15):
    key = api_key()
    if key:
        return f"https://www.google.com/maps/embed/v1/place?key={key}&q={lat:.6f},{lng:.6f}&zoom={zoom}"
    return f"https://maps.google.com/maps?q={lat:.6f},{lng:.6f}&z={zoom}&output=embed"


def location_context(obj):
    path = obj.path() if hasattr(obj, "path") and callable(obj.path) else None
    if path and len(path) > 1:
        km = line_km(path)
        return {"line": True, "points": [{"lat": round(a, 6), "lng": round(b, 6)} for a, b in path],
                "start": fmt(*path[0]), "end": fmt(*path[-1]), "count": len(path), "km": round(km, 2),
                "embed": route_embed(path), "link": route_link(path), "directions": directions_link(*path[0]),
                "text": f"{fmt(*path[0])} to {fmt(*path[-1])}"}
    p = point(obj)
    if not p:
        return None
    lat, lng = p
    return {"lat": lat, "lng": lng, "text": fmt(lat, lng), "embed": embed_url(lat, lng), "link": maps_link(lat, lng),
            "directions": directions_link(lat, lng)}


# ------------------------------------------------------------------ map layers
def _layers():
    """(key, label, list view class, detail url name or callable, title fn) – each layer uses its list's own access rules."""
    from departments import registers
    from departments import views as dv
    from finance import views as fv
    from social import views as sv
    from workflow import views as wv

    def reg(key):
        return registers._views(key)[1]

    def stand_url(p):
        return reverse("finance:area", args=[p.area_id]) if p.area_id else reverse("finance:account", args=[p.account_id])

    return [
        ("centres", "Business centres & farm schemes", fv.AreaList, "finance:area", lambda o: o.name),
        ("stands", "Stands & shops", fv.AreaList, stand_url, lambda o: f"{o.business_name} – Stand {o.stand_number}" if o.business_name
         else f"Stand {o.stand_number}, {o.location}"),
        ("farms", "Farms", sv.FarmList, "social:farm", str),
        ("water", "Water points & boreholes", sv.WaterList, "social:water", str),
        ("facilities", "Schools & clinics", reg("facilities"), "registers:facilities", str),
        ("sanitation", "Ablutions & waste sites", reg("sanitation"), "registers:sanitation", str),
        ("inspections", "Public health inspections", reg("inspections"), "registers:inspections", str),
        ("wildlife", "Wildlife sightings", sv.WildlifeList, "social:wildlife", str),
        ("permits", "Sand, mining & forestry sites", sv.PermitList, "social:permit", str),
        ("incidents", "Incidents & disasters", dv.IncidentList, "departments:incident", str),
        ("projects", "Projects", dv.ProjectList, "departments:project", str),
        ("roads", "Roads", reg("roads"), "registers:roads", str),
        ("lights", "Public lighting", reg("lights"), "registers:lights", str),
        ("land", "Land bank", reg("land"), "registers:land", str),
        ("assets", "Assets & infrastructure", dv.AssetList, "departments:asset", str),
        ("faults", "Reported faults", wv.RequestList, "workflow:request", lambda o: f"{o.reference} – {o.get_category_display()}"),
    ]


def _queryset(key, view_cls, request):
    from finance.models import Property, TradingArea

    v = view_cls()
    v.request, v.args, v.kwargs = request, (), {}
    if key == "centres":
        qs = TradingArea.objects.alive().filter(is_active=True)
    elif key == "stands":
        qs = Property.objects.alive().filter(is_active=True).select_related("area")
    else:
        qs = v.scope(v.base_queryset())
    if hasattr(qs.model, "gps"):
        return qs.exclude(gps="")
    return qs.filter(latitude__isnull=False, longitude__isnull=False)


def available_layers(user):
    if not (user.is_authenticated and getattr(user, "is_staff_member", False)):
        return []
    out = [(k, label) for k, label, cls, _u, _t in _layers() if not cls.required_caps or user.has_cap(*cls.required_caps)]
    # every officer can log a fault; the map is for officers who keep located registers (faults then show on it too)
    return out if any(k != "faults" for k, _l in out) else []


def map_points(request, limit=3000):
    """Every located record the officer may see: [{layer, layer_label, title, subtitle, lat, lng, url, link}]."""
    user = request.user
    out = []
    allowed = {k for k, _l in available_layers(user)}
    for key, label, cls, url, title in _layers():
        if key not in allowed:
            continue
        for obj in _queryset(key, cls, request)[:limit]:
            p = point(obj)
            if not p:
                continue
            status = obj.get_status_display() if hasattr(obj, "get_status_display") else ""
            ward = getattr(obj, "ward", None)
            path = obj.path() if hasattr(obj, "path") and callable(obj.path) else None
            extra = {"path": [[round(a, 6), round(b, 6)] for a, b in path], "embed": route_embed(path)} if path and len(path) > 1 else {}
            out.append({**extra, "id": str(obj.pk), "layer": key, "layer_label": label, "title": title(obj),
                        "subtitle": " · ".join(x for x in (f"Ward {ward}" if ward else "", status) if x),
                        "lat": round(p[0], 6), "lng": round(p[1], 6),
                        "url": url(obj) if callable(url) else reverse(url, args=[obj.pk]),
                        "link": route_link(path) if extra else maps_link(*p)})
    return out
