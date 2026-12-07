from django.contrib import admin

from .models import GisFeature, GisLayer


@admin.register(GisLayer)
class GisLayerAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "department", "visible", "is_deleted")
    list_filter = ("kind", "department", "is_deleted")


@admin.register(GisFeature)
class GisFeatureAdmin(admin.ModelAdmin):
    list_display = ("name", "layer", "ward", "area_ha", "length_km", "is_deleted")
    list_filter = ("layer", "is_deleted")
    search_fields = ("name",)
