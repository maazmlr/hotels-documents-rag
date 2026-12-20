from django.contrib import admin

from .models import RatePlan, RoomType, RoomTypeRate


@admin.register(RoomType)
class RoomTypeAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'size_sqft', 'min_capacity', 'max_capacity']

    def get_readonly_fields(self, request, obj=None):
        # Seeded names ("Standard") are not among the model's choices, so an
        # editable name field would block saving any other change.
        return ['name'] if obj else []


@admin.register(RatePlan)
class RatePlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'board_basis', 'cancellation_type', 'is_active']


@admin.register(RoomTypeRate)
class RoomTypeRateAdmin(admin.ModelAdmin):
    list_display = ['room_type', 'rate_plan', 'nightly_rate']
    list_editable = ['nightly_rate']
    list_filter = ['rate_plan']
