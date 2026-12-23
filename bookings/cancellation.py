from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from rooms.models import RatePlan

from .models import Booking

CHECK_IN_TIME = time(14, 0)
FREE_CANCELLATION_WINDOW = timedelta(hours=48)

FREE = 'free'
ONE_NIGHT_CHARGE = 'one_night_charge'
NO_REFUND = 'no_refund'


class CannotCancel(Exception):
    """The booking is not in a state that can be cancelled."""


@dataclass
class Outcome:
    kind: str
    charge: Decimal
    text: str

    def as_dict(self):
        return {'kind': self.kind, 'charge': f'{self.charge:.2f}', 'currency': settings.CURRENCY, 'text': self.text}


def check_in_datetime(booking):
    return datetime.combine(booking.check_in, CHECK_IN_TIME, tzinfo=ZoneInfo(settings.HOTEL_TIME_ZONE))


def ensure_cancellable(booking, now=None):
    now = now or timezone.now()
    if booking.status != Booking.Status.CONFIRMED:
        raise CannotCancel(f'This booking is {booking.get_status_display().lower()} and cannot be cancelled.')
    today = timezone.localdate(now, timezone=ZoneInfo(settings.HOTEL_TIME_ZONE))
    if booking.check_in < today:
        raise CannotCancel('The check-in date has already passed, so this booking cannot be cancelled.')


def cancellation_outcome(booking, now=None):
    now = now or timezone.now()
    if booking.cancellation_type == RatePlan.CancellationType.NON_REFUNDABLE:
        return Outcome(NO_REFUND, Decimal('0.00'), 'This non-refundable booking cannot be cancelled for a refund.')
    if check_in_datetime(booking) - now > FREE_CANCELLATION_WINDOW:
        return Outcome(FREE, Decimal('0.00'), 'Free cancellation: no charge.')
    charge = booking.nightly_rate * booking.rooms_count
    return Outcome(
        ONE_NIGHT_CHARGE, charge,
        'Cancelling within 48 hours of check-in incurs a one-night charge.',
    )


def cancel(booking, now=None):
    """Cancel a confirmed booking and return the outcome that applied."""
    now = now or timezone.now()
    ensure_cancellable(booking, now)
    outcome = cancellation_outcome(booking, now)
    booking.status = Booking.Status.CANCELLED
    booking.cancelled_at = now
    booking.save(update_fields=['status', 'cancelled_at', 'updated_at'])
    return outcome
