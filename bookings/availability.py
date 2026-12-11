"""Availability and pricing rules, shared by search and booking creation."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from rooms.models import Room, RoomTypeRate

from .models import Booking

MAX_NIGHTS = 30
MAX_ADULTS = 8
MAX_CHILDREN = 6
MAX_ROOMS = 5


def hotel_today():
    return timezone.localdate(timezone=ZoneInfo(settings.HOTEL_TIME_ZONE))


def available_rooms(room_type, check_in, check_out):
    """Rooms of this type that are free on every night of the stay."""
    # "occupied" and "reserved" describe the room today, so only maintenance
    # removes it from future inventory.
    inventory = (
        Room.objects.filter(room_type=room_type)
        .exclude(status=Room.StatusChoices.MAINTENANCE)
        .count()
    )

    holds_room = Q(status__in=[Booking.Status.CONFIRMED, Booking.Status.CHECKED_IN]) | (
        Q(status=Booking.Status.PENDING)
        & (Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
    )
    overlapping = list(
        Booking.objects.filter(
            holds_room,
            room_type=room_type,
            check_in__lt=check_out,
            check_out__gt=check_in,
        ).values_list('check_in', 'check_out', 'rooms_count')
    )

    nights = (check_out - check_in).days
    peak = max(
        sum(count for start, end, count in overlapping if start <= night < end)
        for night in (check_in + timedelta(days=offset) for offset in range(nights))
    )
    return max(inventory - peak, 0)


def fits_capacity(room_type, adults, children, rooms_count):
    guests = adults + children
    return room_type.min_capacity * rooms_count <= guests <= room_type.max_capacity * rooms_count


def total_price(nightly_rate, nights, rooms_count):
    return nightly_rate * nights * rooms_count


def search(check_in, check_out, adults, children, rooms_count):
    """Bookable room types, each with its priced rate plans."""
    nights = (check_out - check_in).days
    rates = (
        RoomTypeRate.objects.filter(rate_plan__is_active=True)
        .select_related('room_type', 'rate_plan')
        .order_by('room_type__min_capacity', 'room_type__name', '-nightly_rate', 'rate_plan_id')
    )

    results = {}
    for rate in rates:
        room_type = rate.room_type
        if not fits_capacity(room_type, adults, children, rooms_count):
            continue
        if room_type.pk not in results:
            results[room_type.pk] = {
                'room_type': room_type.pk,
                'room_type_name': room_type.get_name_display(),
                'available_rooms': available_rooms(room_type, check_in, check_out),
                'rate_plans': [],
            }
        plan = rate.rate_plan
        results[room_type.pk]['rate_plans'].append({
            'id': plan.pk,
            'name': plan.name,
            'board_basis': plan.board_basis,
            'cancellation_type': plan.cancellation_type,
            'cancellation_terms': plan.cancellation_terms,
            'nightly_rate': rate.nightly_rate,
            'total_price': total_price(rate.nightly_rate, nights, rooms_count),
            'currency': settings.CURRENCY,
        })

    return [result for result in results.values() if result['available_rooms'] >= rooms_count]
