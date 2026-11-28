from django.db.backends.signals import connection_created
from django.db.models import CharField, TextField, Transform
from django.dispatch import receiver


@CharField.register_lookup
@TextField.register_lookup
class SearchLower(Transform):
    lookup_name = "search_lower"
    function = "LOWER"
    bilateral = True

    def as_sqlite(self, compiler, connection):
        return self.as_sql(compiler, connection, function="DOSKA_SEARCH_LOWER")


@receiver(connection_created)
def register_sqlite_search(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        connection.connection.create_function(
            "DOSKA_SEARCH_LOWER", 1, lambda value: value.lower() if value is not None else None,
            deterministic=True,
        )
