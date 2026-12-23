from django.core.validators import MinValueValidator
from django.db import models


class RoomType(models.Model):
    class TypeChoices(models.TextChoices):
        SINGLE = 'single', 'Single Room'
        DOUBLE = 'double', 'Double Room'
        TWIN = 'twin', 'Twin Room'
        TRIPLE = 'triple', 'Triple Room'
        FAMILY = 'family', 'Family Room'
        JUNIOR_SUITE = 'junior_suite', 'Junior Suite'
        EXECUTIVE_SUITE = 'executive_suite', 'Executive / Deluxe Suite'

    name = models.CharField(max_length=20, choices=TypeChoices.choices, unique=True)
    description = models.TextField()
    bed_configuration = models.CharField(max_length=255)
    has_private_bathroom = models.BooleanField(default=True)
    amenities = models.TextField(blank=True)
    min_capacity = models.PositiveSmallIntegerField()
    max_capacity = models.PositiveSmallIntegerField()
    size_sqft = models.PositiveIntegerField('size (sq ft)', null=True, blank=True)
    image = models.ImageField(upload_to='rooms/', blank=True)
    image_alt = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['min_capacity', 'name']
        verbose_name = 'room type'
        verbose_name_plural = 'room types'

    def __str__(self):
        return self.get_name_display()

    @property
    def capacity(self):
        if self.min_capacity == self.max_capacity:
            return str(self.min_capacity)
        return f'{self.min_capacity}-{self.max_capacity}'


class Room(models.Model):
    class StatusChoices(models.TextChoices):
        AVAILABLE = 'available', 'Available'
        OCCUPIED = 'occupied', 'Occupied'
        RESERVED = 'reserved', 'Reserved'
        MAINTENANCE = 'maintenance', 'Maintenance'

    room_number = models.CharField(max_length=20, unique=True)
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name='rooms')
    floor = models.PositiveSmallIntegerField(default=1)
    price_per_night = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=StatusChoices.choices, default=StatusChoices.AVAILABLE)

    class Meta:
        ordering = ['room_number']

    def __str__(self):
        return f'Room {self.room_number} ({self.room_type})'


class RatePlan(models.Model):
    class CancellationType(models.TextChoices):
        FLEXIBLE = 'flexible', 'Flexible'
        NON_REFUNDABLE = 'non_refundable', 'Non-refundable'

    name = models.CharField(max_length=100)
    board_basis = models.CharField(max_length=20, default='room_only')
    cancellation_type = models.CharField(
        max_length=20,
        choices=CancellationType.choices,
        default=CancellationType.FLEXIBLE,
    )
    is_active = models.BooleanField(default=True)
    cancellation_terms = models.TextField(blank=True)

    def __str__(self):
        return self.name


class RoomTypeRate(models.Model):
    """Nightly price (PKR) of one room of a type under a rate plan."""

    room_type = models.ForeignKey(RoomType, on_delete=models.CASCADE, related_name='rates')
    rate_plan = models.ForeignKey(RatePlan, on_delete=models.CASCADE, related_name='rates')
    nightly_rate = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        ordering = ['room_type', 'rate_plan']
        constraints = [
            models.UniqueConstraint(fields=['room_type', 'rate_plan'], name='unique_rate_per_room_type_and_plan'),
            models.CheckConstraint(condition=models.Q(nightly_rate__gte=0), name='room_type_rate_gte_0'),
        ]

    def __str__(self):
        return f'{self.room_type} / {self.rate_plan}: {self.nightly_rate}'
