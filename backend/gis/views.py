"""GIS: the council's map with drawn layers (wards, zoning, parcels, roads), register overlays, import and export."""
import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from accounts.decorators import cap_required
from core import audit
from core.models import AuditLog

from . import geometry, io
from .forms import ImportForm, LayerForm
from .models import GisFeature, GisLayer

COLOURS = ["#417690", "#c0392b", "#27ae60", "#8e44ad", "#d35400", "#16a085", "#2c3e50", "#b7950b", "#e84393", "#0984e3"]


def _layers_payload():
    layers = list(GisLayer.objects.alive())
    feats = {}
    for f in GisFeature.objects.alive().filter(layer__in=layers).order_by("name"):
        feats.setdefault(f.layer_id, []).append(f.as_geojson())
    return [{"id": str(l.pk), "name": l.name, "kind": l.kind, "colour": l.colour, "visible": l.visible,
             "features": {"type": "FeatureCollection", "features": feats.get(l.pk, [])}} for l in layers]


def _registers(request):
    """Located register records (stands, business centres, boreholes ...) the officer may see, as map overlays."""
    from core import geo

    if not geo.available_layers(request.user):
        return []
    colour = {k: COLOURS[i % len(COLOURS)] for i, (k, _l, *_r) in enumerate(geo._layers())}
    groups = {}
    for p in geo.map_points(request):
        g = groups.setdefault(p["layer"], {"key": p["layer"], "name": p["layer_label"], "colour": colour.get(p["layer"], "#417690"), "points": []})
        g["points"].append({k: p.get(k) for k in ("lat", "lng", "title", "url", "subtitle", "path") if p.get(k) is not None})
    return list(groups.values())


@cap_required("gis.view", "gis.manage")
def gis_map(request):
    return render(request, "gis/map.html", {
        "title": "GIS", "layers": _layers_payload(), "registers": _registers(request),
        "can_manage": request.user.has_cap("gis.manage"),
    })


def _bad(msg, status=400):
    return JsonResponse({"error": msg}, status=status)


@cap_required("gis.manage")
@require_POST
def feature_save(request, pk=None):
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return _bad("The request could not be read.")
    f = get_object_or_404(GisFeature, pk=pk, is_deleted=False) if pk else GisFeature(created_by=request.user)
    if not pk:
        f.layer = GisLayer.objects.alive().filter(pk=data.get("layer")).first()
        if f.layer is None:
            return _bad("Choose a layer.")
    elif data.get("layer"):
        f.layer = GisLayer.objects.alive().filter(pk=data["layer"]).first() or f.layer
    if "geometry" in data:
        f.geometry = data["geometry"]
    if "name" in data:
        f.name = str(data.get("name") or "")[:200]
    if "ward" in data:
        try:
            f.ward = int(data["ward"]) if data["ward"] not in (None, "") else None
        except (TypeError, ValueError):
            return _bad("The ward must be a number.")
    if isinstance(data.get("properties"), dict):
        f.properties = {str(k)[:60]: str(v)[:500] for k, v in data["properties"].items() if str(k).strip()}
    try:
        f.geometry = geometry.clean(f.geometry)
    except ValidationError as e:
        return _bad(" ".join(e.messages))
    if geometry.kind(f.geometry) != f.layer.kind:
        return _bad(f"'{f.layer}' holds {f.layer.get_kind_display().lower()}.")
    f.save()
    audit.log(AuditLog.Action.UPDATE if pk else AuditLog.Action.CREATE, f, message=f"GIS feature '{f}' in layer '{f.layer}' {'changed' if pk else 'drawn'}")
    return JsonResponse(f.as_geojson(), status=200 if pk else 201)


@cap_required("gis.manage")
@require_POST
def feature_delete(request, pk):
    f = get_object_or_404(GisFeature, pk=pk, is_deleted=False)
    f.soft_delete()
    audit.log(AuditLog.Action.DELETE, f, message=f"GIS feature '{f}' removed from layer '{f.layer}'")
    return JsonResponse({"ok": True})


@cap_required("gis.view", "gis.manage")
def layer_list(request):
    from django.db.models import Count, Q, Sum

    layers = GisLayer.objects.alive().annotate(n=Count("features", filter=Q(features__is_deleted=False)),
                                               ha=Sum("features__area_ha", filter=Q(features__is_deleted=False)),
                                               km=Sum("features__length_km", filter=Q(features__is_deleted=False)))
    return render(request, "gis/layers.html", {"title": "GIS layers", "layers": layers, "can_manage": request.user.has_cap("gis.manage")})


@cap_required("gis.manage")
def layer_form(request, pk=None):
    layer = get_object_or_404(GisLayer, pk=pk, is_deleted=False) if pk else None
    form = LayerForm(request.POST or None, instance=layer)
    if request.method == "POST" and form.is_valid():
        new = layer is None
        obj = form.save(commit=False)
        if new:
            obj.created_by = request.user
        obj.save()
        audit.log(AuditLog.Action.CREATE if new else AuditLog.Action.UPDATE, obj, message=f"GIS layer '{obj}' {'created' if new else 'changed'}")
        messages.success(request, f"Layer '{obj}' saved.")
        return redirect("gis:layers")
    features = layer.features.alive().order_by("name") if layer else []
    return render(request, "gis/layer_form.html", {"form": form, "object": layer, "features": features,
                                                   "title": f"Change layer: {layer}" if layer else "Add layer"})


@cap_required("gis.manage")
def layer_delete(request, pk):
    from django.urls import reverse

    layer = get_object_or_404(GisLayer, pk=pk, is_deleted=False)
    back = reverse("gis:layer_edit", args=[pk])
    ctx = {"title": "Delete layer", "obj": layer, "obj_name": "layer", "ask_reason": True, "back": back, "next": ""}
    if request.method != "POST":
        return render(request, "generic/confirm_delete.html", ctx)
    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        return render(request, "generic/confirm_delete.html", {**ctx, "error": "Give a reason."})
    with transaction.atomic():
        for f in layer.features.alive():
            f.soft_delete()
        layer.name = f"{layer.name} (deleted {layer.pk.hex[:6]})"[:120]
        layer.is_deleted = True
        layer.save(update_fields=["name", "is_deleted", "updated_at"])
    audit.log(AuditLog.Action.DELETE, layer, message=f"GIS layer deleted: {reason}")
    messages.success(request, "Layer deleted.")
    return redirect("gis:layers")


@cap_required("gis.manage")
def import_view(request):
    form = ImportForm(request.POST or None, request.FILES or None, initial={"layer": request.GET.get("layer")})
    if request.method == "POST" and form.is_valid():
        try:
            feats = io.read_upload(form.cleaned_data["file"])
        except ValidationError as e:
            form.add_error("file", " ".join(e.messages))
        else:
            kinds = {geometry.kind(f["geometry"]) for f in feats}
            with transaction.atomic():
                layer = form.cleaned_data["layer"]
                if layer is None:
                    kind = kinds.pop() if len(kinds) == 1 else GisLayer.Kind.POLYGON
                    n = GisLayer.objects.count()
                    layer = GisLayer.objects.create(name=form.cleaned_data["new_name"].strip(), kind=kind,
                                                    colour=COLOURS[n % len(COLOURS)], created_by=request.user)
                elif kinds - {layer.kind}:
                    form.add_error("layer", f"'{layer}' holds {layer.get_kind_display().lower()}; the file has other shapes.")
                    return render(request, "gis/import.html", {"form": form, "title": "Import GIS file"})
                elif form.cleaned_data["replace"]:
                    for old in layer.features.alive():
                        old.soft_delete()
                for f in feats:
                    GisFeature.objects.create(layer=layer, created_by=request.user, **f)
            audit.log(AuditLog.Action.CREATE, layer, message=f"{len(feats)} features imported into GIS layer '{layer}' from {form.cleaned_data['file'].name}")
            messages.success(request, f"{len(feats)} features imported into '{layer}'.")
            return redirect("gis:layers")
    return render(request, "gis/import.html", {"form": form, "title": "Import GIS file"})


@cap_required("gis.view", "gis.manage")
def export(request, pk, fmt):
    layer = get_object_or_404(GisLayer, pk=pk, is_deleted=False)
    features = list(layer.features.alive().order_by("name"))
    body, ctype = {"geojson": (io.to_geojson, "application/geo+json"), "kml": (io.to_kml, "application/vnd.google-earth.kml+xml"),
                   "csv": (io.to_csv, "text/csv")}[fmt]
    resp = HttpResponse(body(layer, features), content_type=ctype)
    resp["Content-Disposition"] = f'attachment; filename="{slugify(layer.name) or "layer"}.{fmt}"'
    audit.log(AuditLog.Action.EXPORT, layer,
              message=f"GIS layer '{layer}' exported as {fmt.upper()}")
    return resp
