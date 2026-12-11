from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Min

from rooms.models import RatePlan, RoomType, RoomTypeRate

# Sample plans. The multiplier is applied to the room type's lowest room price
# only when a rate is first created; edit prices in the admin afterwards.
PLANS = [
    (
        "Flexible",
        RatePlan.CancellationType.FLEXIBLE,
        "Free cancellation up to 48 hours before check-in.",
        Decimal("1.00"),
    ),
    (
        "Non-refundable",
        RatePlan.CancellationType.NON_REFUNDABLE,
        "This rate cannot be cancelled or refunded.",
        Decimal("0.90"),
    ),
]


class Command(BaseCommand):
    help = "Seed rate plans and a nightly price per room type (never overwrites existing data)"

    @transaction.atomic
    def handle(self, *args, **options):
        room_types = RoomType.objects.annotate(base_price=Min("rooms__price_per_night"))

        for name, cancellation_type, terms, multiplier in PLANS:
            plan, created = RatePlan.objects.get_or_create(
                name=name,
                defaults={"cancellation_type": cancellation_type, "cancellation_terms": terms},
            )
            self.stdout.write(f"{'Created' if created else 'Kept'} rate plan: {name}")

            for room_type in room_types:
                if room_type.base_price is None:
                    self.stdout.write(f"  Skipped {room_type.name}: it has no rooms")
                    continue
                rate, created = RoomTypeRate.objects.get_or_create(
                    room_type=room_type,
                    rate_plan=plan,
                    defaults={"nightly_rate": (room_type.base_price * multiplier).quantize(Decimal("0.01"))},
                )
                self.stdout.write(
                    f"  {'Created' if created else 'Kept'} {room_type.name}: {rate.nightly_rate}"
                )

        self.stdout.write(self.style.SUCCESS("Rate plans are ready."))
