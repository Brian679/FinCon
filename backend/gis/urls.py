from django.urls import path, re_path

from . import views

app_name = "gis"
urlpatterns = [
    path("", views.gis_map, name="map"),
    path("layers/", views.layer_list, name="layers"),
    path("layers/new/", views.layer_form, name="layer_new"),
    path("layers/<uuid:pk>/", views.layer_form, name="layer_edit"),
    path("layers/<uuid:pk>/delete/", views.layer_delete, name="layer_delete"),
    re_path(r"^layers/(?P<pk>[0-9a-f-]{36})/export\.(?P<fmt>geojson|kml|csv)$", views.export, name="export"),
    path("import/", views.import_view, name="import"),
    path("features/", views.feature_save, name="feature_new"),
    path("features/<uuid:pk>/", views.feature_save, name="feature_save"),
    path("features/<uuid:pk>/delete/", views.feature_delete, name="feature_delete"),
]
