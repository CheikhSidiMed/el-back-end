import django_filters
from .models import Utilisateur

class UtilisateurFilter(django_filters.FilterSet):
    exclude_roles = django_filters.CharFilter(method='filter_exclude_roles')

    class Meta:
        model = Utilisateur
        fields = []

    def filter_exclude_roles(self, queryset, name, value):
        roles = [r.strip() for r in value.split(',')]
        # main role only: an extra role (e.g. an admin who is also «وكيل») must not hide the user
        return queryset.exclude(role__title__in=roles)
