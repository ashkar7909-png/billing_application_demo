from django.db.models import Q
from .models import Shop


def user_shops(request):
    """Adds a list of shops the current user is a member of or owns to the template context."""
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        # Return all shops where the user is a member OR the owner
        shops = Shop.objects.filter(
            Q(members__user=user) | Q(owner=user)
        ).distinct()
        return {'user_shops': shops}
    return {'user_shops': []}
