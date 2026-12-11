from rest_framework import viewsets
from rest_framework.permissions import IsAdminUser

from .models import Guest
from .serializers import GuestSerializer


class GuestViewSet(viewsets.ModelViewSet):
    # Guest records are personal data. Guests are created through POST /api/bookings/.
    queryset = Guest.objects.order_by('id')
    serializer_class = GuestSerializer
    permission_classes = [IsAdminUser]
