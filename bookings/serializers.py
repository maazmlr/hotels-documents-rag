from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException

from guests.models import Guest
from guests.serializers import GuestSerializer
from rooms.models import RatePlan, RoomType, RoomTypeRate

from . import availability
from .models import Booking


class BookingSerializer(serializers.ModelSerializer):
    guest_name = serializers.CharField(source='guest.full_name', read_only=True)
    room_type_name = serializers.CharField(source='room_type.get_name_display', read_only=True)

    class Meta:
        model = Booking
        fields = [
            'id',
            'booking_reference',
            'guest',
            'guest_name',
            'room_type',
            'room_type_name',
            'rate_plan',
            'rate_plan_name',
            'check_in',
            'check_out',
            'adults',
            'children',
            'rooms_count',
            'nightly_rate',
            'total_nights',
            'total_price',
            'cancellation_type',
            'cancellation_terms',
            'special_requests',
            'status',
            'expires_at',
            'confirmed_at',
            'cancelled_at',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'booking_reference',
            'guest_name',
            'room_type_name',
            'rate_plan_name',
            'cancellation_type',
            'cancellation_terms',
            'total_nights',
            'confirmed_at',
            'cancelled_at',
            'created_at',
            'updated_at',
        ]

    def validate(self, attrs):
        instance = Booking(**{**self.get_instance_data(), **attrs})
        # Compute derived values for validation before model save hooks.
        if instance.check_in and instance.check_out and not instance.total_nights:
            nights = (instance.check_out - instance.check_in).days
            if nights > 0:
                instance.total_nights = nights
        if instance.rate_plan_id:
            if not instance.rate_plan_name:
                instance.rate_plan_name = instance.rate_plan.name
            if not instance.cancellation_type:
                instance.cancellation_type = instance.rate_plan.cancellation_type
        if instance.nightly_rate is not None and instance.total_nights and instance.rooms_count and not instance.total_price:
            instance.total_price = instance.nightly_rate * instance.total_nights * instance.rooms_count
        instance.clean()
        attrs['total_nights'] = instance.total_nights
        if not attrs.get('rate_plan_name') and instance.rate_plan_name:
            attrs['rate_plan_name'] = instance.rate_plan_name
        if not attrs.get('cancellation_type') and instance.cancellation_type:
            attrs['cancellation_type'] = instance.cancellation_type
        if instance.total_price is not None and 'total_price' not in attrs:
            attrs['total_price'] = instance.total_price
        return attrs

    def get_instance_data(self):
        if not self.instance:
            return {}
        return {
            field.name: getattr(self.instance, field.name)
            for field in Booking._meta.fields
        }


class NotAvailable(APIException):
    status_code = 409
    default_code = 'not_available'
    default_detail = 'The requested rooms are no longer available for these dates.'

    def __init__(self):
        super().__init__({'detail': self.default_detail, 'code': self.default_code})


def validate_stay_dates(check_in, check_out):
    if check_in < availability.hotel_today():
        raise serializers.ValidationError({'check_in': ['Check-in cannot be in the past.']})
    if check_out <= check_in:
        raise serializers.ValidationError({'check_out': ['Check-out must be after check-in.']})
    if (check_out - check_in).days > availability.MAX_NIGHTS:
        raise serializers.ValidationError(
            {'check_out': [f'Stays are limited to {availability.MAX_NIGHTS} nights.']}
        )


class StaySerializer(serializers.Serializer):
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=availability.MAX_ADULTS)
    children = serializers.IntegerField(min_value=0, max_value=availability.MAX_CHILDREN, default=0)

    def validate(self, attrs):
        validate_stay_dates(attrs['check_in'], attrs['check_out'])
        return attrs


class AvailabilityQuerySerializer(StaySerializer):
    rooms = serializers.IntegerField(min_value=1, max_value=availability.MAX_ROOMS, default=1)


class RatePlanOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    board_basis = serializers.CharField()
    cancellation_type = serializers.CharField()
    cancellation_terms = serializers.CharField()
    nightly_rate = serializers.DecimalField(max_digits=10, decimal_places=2)
    total_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField()


class AvailableRoomTypeSerializer(serializers.Serializer):
    room_type = serializers.IntegerField()
    room_type_name = serializers.CharField()
    available_rooms = serializers.IntegerField()
    rate_plans = RatePlanOptionSerializer(many=True)


class AvailabilitySerializer(serializers.Serializer):
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    nights = serializers.IntegerField()
    currency = serializers.CharField()
    results = AvailableRoomTypeSerializer(many=True)


class BookingCreateSerializer(StaySerializer):
    """Public booking request. Price and status are always set by the server."""

    guest = GuestSerializer()
    room_type = serializers.PrimaryKeyRelatedField(queryset=RoomType.objects.all())
    rate_plan = serializers.PrimaryKeyRelatedField(queryset=RatePlan.objects.filter(is_active=True))
    rooms_count = serializers.IntegerField(min_value=1, max_value=availability.MAX_ROOMS, default=1)
    special_requests = serializers.CharField(max_length=1000, allow_blank=True, default='')

    def validate(self, attrs):
        attrs = super().validate(attrs)
        room_type = attrs['room_type']

        if not availability.fits_capacity(room_type, attrs['adults'], attrs['children'], attrs['rooms_count']):
            raise serializers.ValidationError({'adults': [
                f'Each {room_type.get_name_display()} takes {room_type.capacity} guests.'
            ]})

        rate = RoomTypeRate.objects.filter(room_type=room_type, rate_plan=attrs['rate_plan']).first()
        if rate is None:
            raise serializers.ValidationError(
                {'rate_plan': ['This rate plan is not offered for this room type.']}
            )
        attrs['nightly_rate'] = rate.nightly_rate
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        guest_data = validated_data.pop('guest')
        plan = validated_data['rate_plan']
        check_in = validated_data['check_in']
        check_out = validated_data['check_out']

        # Lock the room type so two requests cannot both take the last room.
        room_type = RoomType.objects.select_for_update().get(pk=validated_data['room_type'].pk)
        if availability.available_rooms(room_type, check_in, check_out) < validated_data['rooms_count']:
            raise NotAvailable()

        guest_data.setdefault('phone', '')
        guest = Guest.objects.filter(**guest_data).first() or Guest.objects.create(**guest_data)

        nights = (check_out - check_in).days
        return Booking.objects.create(
            guest=guest,
            rate_plan_name=plan.name,
            cancellation_type=plan.cancellation_type,
            cancellation_terms=plan.cancellation_terms,
            total_nights=nights,
            total_price=availability.total_price(
                validated_data['nightly_rate'], nights, validated_data['rooms_count']
            ),
            status=Booking.Status.CONFIRMED,
            confirmed_at=timezone.now(),
            **validated_data,
        )


class PublicBookingSerializer(serializers.ModelSerializer):
    """What a guest sees about their own booking."""

    guest = GuestSerializer(read_only=True)
    room_type_name = serializers.CharField(source='room_type.get_name_display', read_only=True)
    currency = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            'booking_reference',
            'status',
            'guest',
            'room_type',
            'room_type_name',
            'rate_plan',
            'rate_plan_name',
            'check_in',
            'check_out',
            'adults',
            'children',
            'rooms_count',
            'nightly_rate',
            'total_nights',
            'total_price',
            'currency',
            'cancellation_type',
            'cancellation_terms',
            'special_requests',
        ]

    def get_currency(self, booking) -> str:
        return settings.CURRENCY

    def to_representation(self, booking):
        data = super().to_representation(booking)
        data['guest'].pop('id', None)
        return data


class BookingLookupSerializer(serializers.Serializer):
    # A plain string, so a malformed reference gets the same 404 as a wrong one.
    booking_reference = serializers.CharField(max_length=64)
    email = serializers.EmailField()
