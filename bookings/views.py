import uuid

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAdminUser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import availability
from .models import Booking
from .serializers import (
    AvailabilityQuerySerializer,
    AvailabilitySerializer,
    BookingCreateSerializer,
    BookingLookupSerializer,
    BookingSerializer,
    PublicBookingSerializer,
)


class AvailabilityView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'availability'

    @extend_schema(parameters=[AvailabilityQuerySerializer], responses=AvailabilitySerializer)
    def get(self, request):
        query = AvailabilityQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        stay = query.validated_data

        results = availability.search(
            stay['check_in'], stay['check_out'], stay['adults'], stay['children'], stay['rooms']
        )
        return Response(AvailabilitySerializer({
            'check_in': stay['check_in'],
            'check_out': stay['check_out'],
            'nights': (stay['check_out'] - stay['check_in']).days,
            'currency': settings.CURRENCY,
            'results': results,
        }).data)


class BookingViewSet(viewsets.ModelViewSet):
    """Anyone may create a booking or look up their own; everything else is staff only."""

    queryset = Booking.objects.select_related('guest', 'room_type', 'rate_plan').all()
    serializer_class = BookingSerializer
    public_throttle_scopes = {'create': 'booking_create', 'lookup': 'booking_lookup'}

    def get_permissions(self):
        if self.action in self.public_throttle_scopes:
            return [AllowAny()]
        return [IsAdminUser()]

    def get_throttles(self):
        self.throttle_scope = self.public_throttle_scopes.get(self.action)
        return [ScopedRateThrottle()] if self.throttle_scope else []

    @extend_schema(request=BookingCreateSerializer, responses={201: PublicBookingSerializer})
    def create(self, request, *args, **kwargs):
        serializer = BookingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        booking = serializer.save()
        return Response(PublicBookingSerializer(booking).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=BookingLookupSerializer, responses=PublicBookingSerializer)
    @action(detail=False, methods=['post'])
    def lookup(self, request):
        serializer = BookingLookupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            reference = uuid.UUID(serializer.validated_data['booking_reference'])
        except ValueError:
            raise NotFound('Booking not found.')

        booking = self.get_queryset().filter(
            booking_reference=reference,
            guest__email__iexact=serializer.validated_data['email'],
        ).first()
        if booking is None:
            raise NotFound('Booking not found.')
        return Response(PublicBookingSerializer(booking).data)
