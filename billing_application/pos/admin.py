from django.contrib import admin
from .models import Shop, ShopMembership


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'created_at')
    search_fields = ('name', 'owner__username')


@admin.register(ShopMembership)
class ShopMembershipAdmin(admin.ModelAdmin):
    list_display = ('shop', 'user', 'role', 'created_at')
    list_filter = ('role',)
    search_fields = ('shop__name', 'user__username')
