from django.contrib.admin.apps import AdminConfig


class CampusAdminConfig(AdminConfig):
    default_site = "config.admin_site.CampusAdminSite"

    def ready(self):
        from . import admin_search  # noqa: F401

        super().ready()
