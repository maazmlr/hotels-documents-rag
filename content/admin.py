from django.contrib import admin

from .models import Facility, Faq, HotelInfo, PageText, Photo, Policy


@admin.register(HotelInfo)
class HotelInfoAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not HotelInfo.objects.exists()


@admin.register(Facility)
class FacilityAdmin(admin.ModelAdmin):
    list_display = ['title', 'group', 'order']
    list_editable = ['order']


@admin.register(Policy)
class PolicyAdmin(admin.ModelAdmin):
    list_display = ['title', 'order']
    list_editable = ['order']


@admin.register(Faq)
class FaqAdmin(admin.ModelAdmin):
    list_display = ['question', 'order']
    list_editable = ['order']


@admin.register(PageText)
class PageTextAdmin(admin.ModelAdmin):
    list_display = ['slug', 'title']


@admin.register(Photo)
class PhotoAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'placement', 'order']
    list_filter = ['placement']
    list_editable = ['order']
