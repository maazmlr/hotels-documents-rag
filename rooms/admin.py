from django.contrib import admin

from .models import RatePlan, RoomTypeRate


@admin.register(RatePlan)
class RatePlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'board_basis', 'cancellation_type', 'is_active']


@admin.register(RoomTypeRate)
class RoomTypeRateAdmin(admin.ModelAdmin):
    list_display = ['room_type', 'rate_plan', 'nightly_rate']
    list_editable = ['nightly_rate']
    list_filter = ['rate_plan']
