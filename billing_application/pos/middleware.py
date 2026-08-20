from django.db.models import Q


class CurrentShopMiddleware:
    """Sets request.shop based on session or the user's first shop membership.

    Behavior:
    - If 'current_shop' is in session, tries to fetch that shop.
    - Otherwise, picks the first shop the user is a member of (if authenticated).
    - If no shop found, request.shop is None.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.shop = None
        if request.user.is_authenticated:
            shop_id = request.session.get('current_shop')
            if shop_id:
                from .models import Shop
                shop = Shop.objects.filter(id=shop_id).first()
                if shop and shop.is_active and (shop.owner == request.user or shop.members.filter(user=request.user).exists()):
                    request.shop = shop
                else:
                    request.shop = None
                    request.session.pop('current_shop', None)
            if request.shop is None:
                # fallback to the first shop membership
                from .models import Shop
                shop = Shop.objects.filter(is_active=True).filter(
                    Q(owner=request.user) | Q(members__user=request.user)
                ).distinct().order_by('name').first()
                if shop:
                    request.shop = shop
                    request.session['current_shop'] = shop.id
        return self.get_response(request)
