import hashlib

from django.conf import settings

_ASSET_DIRS = ("css", "js", "vendor", "admin/css", "admin/js")


def asset_version():
    """Short fingerprint of the site's own CSS/JS. It changes whenever a deployment changes a stylesheet or script, so
    browsers and the offline cache (service worker) fetch the new files instead of keeping old ones."""
    h = hashlib.sha1()
    for base in settings.STATICFILES_DIRS:
        for sub in _ASSET_DIRS:
            folder = base / sub
            if folder.is_dir():
                for f in sorted(folder.rglob("*")):
                    if f.suffix in (".css", ".js") and f.is_file():
                        st = f.stat()
                        h.update(f"{f.relative_to(base)}:{st.st_size}:{int(st.st_mtime)}".encode())
    return h.hexdigest()[:10]


ASSET_VERSION = asset_version()   # computed once per process start (each Reload on PythonAnywhere)


def council(request):
    kind = getattr(request, "site_kind", "client")
    ctx = {
        "COUNCIL": settings.COUNCIL,
        "ASSET_VERSION": ASSET_VERSION,
        "SITE_KIND": kind,
        "STAFF_LOGIN_URL": (settings.STAFF_SITE_URL.rstrip("/") + "/staff/login/") if settings.STAFF_SITE_URL else "/staff/login/",
        "PUBLIC_URL": settings.PUBLIC_SITE_URL.rstrip("/") + "/" if settings.PUBLIC_SITE_URL else "/",
    }
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        ctx["unread_notifications"] = user.notifications.filter(is_read=False, is_deleted=False).count()
        if hasattr(user, "nav_items"):
            ctx["nav_items"] = user.nav_items()
            from accounts.navigation import grouped

            ctx["nav_groups"] = grouped(ctx["nav_items"])
    return ctx
