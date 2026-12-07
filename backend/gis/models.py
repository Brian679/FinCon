"""GIS layers: ward boundaries, zoning, parcels, roads, pipelines - anything drawn on the map as points, lines or areas.

Geometry is stored as GeoJSON (longitude, latitude in WGS84), so no spatial database is needed."""
from django.db import models

from core.models import Department, SyncModel

from . import geometry


class GisLayer(SyncModel):
    class Kind(models.TextChoices):
        POINT = "point", "Points"
        LINE = "line", "Lines"
        POLYGON = "polygon", "Areas (polygons)"

    name = models.CharField(max_length=120, unique=True, error_messages={"unique": "A layer with this name already exists."})
    kind = models.CharField("Type", max_length=10, choices=Kind.choices, default=Kind.POLYGON)
    colour = models.CharField(max_length=7, default="#417690")
    department = models.CharField(max_length=10, choices=Department.choices, blank=True)
    description = models.TextField(blank=True)
    visible = models.BooleanField("Shown when the map opens", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "GIS layer"

    def __str__(self):
        return self.name


class GisFeature(SyncModel):
    layer = models.ForeignKey(GisLayer, on_delete=models.CASCADE, related_name="features")
    name = models.CharField(max_length=200, blank=True)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    geometry = models.JSONField()
    properties = models.JSONField(default=dict, blank=True)
    area_ha = models.DecimalField("Area (ha)", max_digits=14, decimal_places=4, null=True, blank=True)
    length_km = models.DecimalField("Length (km)", max_digits=12, decimal_places=3, null=True, blank=True)

    class Meta:
        ordering = ["layer", "name"]
        verbose_name = "GIS feature"

    def __str__(self):
        return self.name or f"{self.layer} feature"

    def save(self, *args, **kwargs):
        self.geometry = geometry.clean(self.geometry)
        area, length = geometry.area_ha(self.geometry), geometry.length_km(self.geometry)
        self.area_ha = round(area, 4) if area else None
        self.length_km = round(length, 3) if length else None
        super().save(*args, **kwargs)

    def as_geojson(self):
        return {"type": "Feature", "id": str(self.pk), "geometry": self.geometry,
                "properties": {**(self.properties or {}), "name": self.name, "ward": self.ward,
                               "area_ha": float(self.area_ha) if self.area_ha is not None else None,
                               "length_km": float(self.length_km) if self.length_km is not None else None}}
