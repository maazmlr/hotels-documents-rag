import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        CONFIRMED = 'confirmed', 'Confirmed'
        CANCELLED = 'cancelled', 'Cancelled'
        CHECKED_IN = 'checked_in', 'Checked In'
        CHECKED_OUT = 'checked_out', 'Checked Out'
        EXPIRED = 'expired', 'Expired'

    booking_reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    guest = models.ForeignKey('guests.Guest', on_delete=models.PROTECT, related_name='bookings')
    room_type = models.ForeignKey('rooms.RoomType', on_delete=models.PROTECT, related_name='bookings')
    rate_plan = models.ForeignKey('rooms.RatePlan', on_delete=models.PROTECT, related_name='bookings')

    check_in = models.DateField()
    check_out = models.DateField()

    adults = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    children = models.PositiveSmallIntegerField(default=0)
    rooms_count = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])

    rate_plan_name = models.CharField(max_length=100)
    nightly_rate = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    total_nights = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    total_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    cancellation_type = models.CharField(max_length=20)
    cancellation_terms = models.TextField(blank=True)

    special_requests = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    expires_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'check_in']),
            models.Index(fields=['guest', 'created_at']),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(check_out__gt=models.F('check_in')), name='booking_checkout_after_checkin'),
            models.CheckConstraint(condition=models.Q(adults__gte=1), name='booking_adults_gte_1'),
            models.CheckConstraint(condition=models.Q(rooms_count__gte=1), name='booking_rooms_count_gte_1'),
            models.CheckConstraint(condition=models.Q(total_nights__gte=1), name='booking_total_nights_gte_1'),
        ]

    def clean(self):
        errors = {}

        if self.check_in and self.check_out and self.check_out <= self.check_in:
            errors['check_out'] = 'Check-out must be after check-in.'

        if self.adults + self.children < 1:
            errors['adults'] = 'At least one guest is required.'

        if self.check_in and self.check_out and self.total_nights:
            expected_nights = (self.check_out - self.check_in).days
            if expected_nights > 0 and self.total_nights != expected_nights:
                errors['total_nights'] = 'Total nights does not match stay dates.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.rate_plan_id:
            if not self.rate_plan_name:
                self.rate_plan_name = self.rate_plan.name
            if not self.cancellation_type:
                self.cancellation_type = self.rate_plan.cancellation_type
        if self.check_in and self.check_out and not self.total_nights:
            nights = (self.check_out - self.check_in).days
            if nights > 0:
                self.total_nights = nights
        super().save(*args, **kwargs)

    def __str__(self):
        return str(self.booking_reference)
