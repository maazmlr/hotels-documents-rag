
from django.core.management.base import BaseCommand
from django.db import transaction

from rooms.models import Room, RoomType


class Command(BaseCommand):
    help = "Seed hotel room types and rooms"

    @transaction.atomic
    def handle(self, *args, **options):

        self.stdout.write("Seeding room types...")

        room_types_data = [
            {
                "name": "Standard",
                "description": "Comfortable standard room for individuals or couples.",
                "bed_configuration": "1 Double Bed",
                "has_private_bathroom": True,
                "amenities": "WiFi, AC, TV, Wardrobe, Desk, Shower",
                "min_capacity": 1,
                "max_capacity": 2,
            },
            {
                "name": "Deluxe",
                "description": "Spacious room with upgraded furnishings and amenities.",
                "bed_configuration": "1 King Bed",
                "has_private_bathroom": True,
                "amenities": "WiFi, AC, Smart TV, Mini Fridge, Wardrobe, Work Desk, Shower",
                "min_capacity": 1,
                "max_capacity": 2,
            },
            {
                "name": "Twin",
                "description": "Room suitable for friends or colleagues.",
                "bed_configuration": "2 Single Beds",
                "has_private_bathroom": True,
                "amenities": "WiFi, AC, TV, Wardrobe, Desk, Shower",
                "min_capacity": 1,
                "max_capacity": 2,
            },
            {
                "name": "Family",
                "description": "Large room suitable for families and small groups.",
                "bed_configuration": "1 King Bed + 2 Single Beds",
                "has_private_bathroom": True,
                "amenities": "WiFi, AC, Smart TV, Mini Fridge, Wardrobe, Sofa, Shower, Bathtub",
                "min_capacity": 2,
                "max_capacity": 4,
            },
        ]

        room_types = {}

        for data in room_types_data:
            name = data["name"]

            room_type, created = RoomType.objects.update_or_create(
                name=name,
                defaults=data,
            )

            room_types[name] = room_type

            self.stdout.write(
                f"{'Created' if created else 'Updated'} room type: {name}"
            )

        self.stdout.write("\nSeeding rooms...")

        rooms_data = [
            # Floor 0
            ("001", 0, 5000, "Standard"),
            ("002", 0, 5000, "Standard"),
            ("003", 0, 5500, "Twin"),
            ("004", 0, 5500, "Twin"),

            # Floor 1
            ("101", 1, 5000, "Standard"),
            ("102", 1, 5000, "Standard"),
            ("103", 1, 5500, "Twin"),
            ("104", 1, 5500, "Twin"),
            ("105", 1, 7500, "Deluxe"),
            ("106", 1, 7500, "Deluxe"),

            # Floor 2
            ("201", 2, 5000, "Standard"),
            ("202", 2, 5000, "Standard"),
            ("203", 2, 5500, "Twin"),
            ("204", 2, 5500, "Twin"),
            ("205", 2, 7500, "Deluxe"),
            ("206", 2, 7500, "Deluxe"),
            ("207", 2, 10000, "Family"),
            ("208", 2, 10000, "Family"),

            # Floor 3
            ("301", 3, 10000, "Family"),
            ("302", 3, 10000, "Family"),
        ]

        for number, floor, price, room_type_name in rooms_data:

            Room.objects.update_or_create(
                room_number=number,
                defaults={
                    "floor": floor,
                    "price_per_night": price,
                    "status": "available",
                    "room_type": room_types[room_type_name],
                },
            )

            self.stdout.write(f"Processed room: {number}")

        self.stdout.write(
            self.style.SUCCESS(
                "\nSuccessfully seeded 4 room types and 20 rooms."
            )
        )
