from rest_framework.routers import DefaultRouter

from .views import RoomTypeViewSet, RoomViewSet

router = DefaultRouter()
router.register('room-types', RoomTypeViewSet)
router.register('rooms', RoomViewSet)

urlpatterns = router.urls
