"""Initial hotel content, copied from the frontend (content/site.ts and the pages).

Safe to re-run: a section that already has data is left alone.
"""
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from content.models import Facility, HotelInfo, PageText, Photo, Policy
from rooms.models import RoomType

SAMPLE_NOTICE = (
    "Sample content: classification, address, contact details, hours and policies shown here are "
    "illustrative and must be approved by hotel management before publication."
)
ADDRESS = "Sample Address, Block 5, Clifton, Karachi, Sindh, Pakistan"
SHORT_DESCRIPTION = (
    "The Cove House Karachi offers a comfortable and welcoming accommodation experience in Clifton. "
    "With thoughtfully designed rooms, essential modern amenities and convenient access to Karachi's "
    "popular commercial and leisure destinations, it is an ideal choice for business and leisure travellers."
)
LONG_DESCRIPTION = [
    "Welcome to The Cove House Karachi, a boutique hotel designed around comfort, convenience and "
    "personalised hospitality.",
    "Located in Clifton, Karachi, the hotel offers a selection of Standard, Twin, Deluxe and Family "
    "rooms. Each room is designed to provide a relaxing environment with comfortable bedding, modern "
    "facilities and essential amenities.",
    "Whether you are visiting Karachi for business, spending time with family or exploring the city, "
    "The Cove House provides a welcoming place to stay.",
    "Our focus is simple: comfortable accommodation, attentive service and a hassle-free booking experience.",
]

HOTEL = {
    "name": "The Cove House Karachi",
    "short_name": "The Cove House",
    "tagline": "A Comfortable Stay in the Heart of Karachi",
    "type": "Boutique Hotel",
    "category": "3-Star Boutique Hotel (sample classification, not an official rating)",
    "location": "Clifton, Karachi, Sindh, Pakistan",
    "address": ADDRESS,
    "short_description": SHORT_DESCRIPTION,
    "long_description": "\n\n".join(LONG_DESCRIPTION),
    "languages": "English\nUrdu",
    "target_guests": "Business travellers\nFamilies\nCouples\nTourists\nShort-stay guests",
    "phone": "+92 300 0000000",
    "email": "reservations@example.com",
    "website": "www.example.com",
    "reception_hours": "24 hours",
    "enquiry_hours": "Daily, 9:00 AM – 10:00 PM",
    "instagram": "@thecovehouse",
    "facebook": "The Cove House Karachi",
    "sample_notice": SAMPLE_NOTICE,
    "policies_notice": (
        "All policies and charges are illustrative sample content and must be approved by hotel "
        "management before publication."
    ),
}

EVERY_ROOM, EXTRAS, SERVICE = "In every room", "Deluxe and Family extras", "Service"
FACILITIES = [
    ("24-hour reception", "Our reception desk is staffed around the clock (sample hours).", "concierge", SERVICE),
    ("Wi-Fi", "Wi-Fi is available in every room type.", "wifi", EVERY_ROOM),
    ("Air conditioning", "Every room is air conditioned.", "snowflake", EVERY_ROOM),
    ("Private bathroom", "Every room has a private bathroom with complimentary toiletries.", "bath", EVERY_ROOM),
    ("Work desk", "A work desk in each room suits business travellers.", "desk", EVERY_ROOM),
    ("Television and wardrobe", "Every room includes a television and a wardrobe.", "tv", EVERY_ROOM),
    ("Mini refrigerator", "Available in Deluxe and Family rooms.", "fridge", EXTRAS),
    ("English and Urdu spoken", "Our team can assist you in English and Urdu.", "languages", SERVICE),
]

POLICIES = [
    ("Check-in and check-out", [
        "Check-in: 2:00 PM",
        "Check-out: 12:00 PM",
        "Early check-in: subject to availability.",
        "Late check-out: subject to availability and additional charges.",
    ]),
    ("Children", [
        "Children are welcome.",
        "Children must be included in the booking occupancy.",
        "Additional bedding is subject to availability.",
    ]),
    ("Cancellation", [
        "Flexible bookings can be cancelled free of charge up to 48 hours before check-in.",
        "Cancellations within 48 hours may incur a one-night charge.",
        "Non-refundable bookings cannot be cancelled for a refund.",
    ]),
    ("Payment", [
        "Payment arrangements are confirmed by the hotel.",
        "Rates are displayed in Pakistani Rupees (PKR).",
        "Additional services may incur separate charges.",
    ]),
    ("General rules", [
        "Valid identification is required at check-in.",
        "Guests must provide accurate booking information.",
        "Smoking is not permitted inside guest rooms.",
        "Guests are expected to respect other hotel residents.",
        "Special requests are subject to availability.",
    ]),
]

PAGES = {
    "home": {
        "title": "Comfort, convenience and personalised hospitality",
        "description": "A boutique hotel in Clifton, Karachi.",
        "body": "\n\n".join(LONG_DESCRIPTION[2:]),
    },
    "about": {
        "title": "The Cove House Karachi",
        "description": "A Comfortable Stay in the Heart of Karachi",
        "body": "\n\n".join(LONG_DESCRIPTION),
        "notice": SAMPLE_NOTICE,
    },
    "rooms": {
        "title": "Rooms and rates",
        "description": (
            "Every room has a private bathroom, air conditioning and Wi-Fi. "
            "Prices are in Pakistani Rupees (PKR)."
        ),
    },
    "facilities": {
        "title": "Comfort, the essentials done well",
        "description": (
            "Every room includes the essentials listed below, with a few extras in our Deluxe and Family rooms."
        ),
        "notice": "Sample photo for demonstration.",
    },
    "gallery": {
        "title": "A look inside",
        "description": "Select any photo to view it larger. Photos are sample images for demonstration.",
    },
    "contact": {
        "title": "Contact The Cove House",
        "description": "For bookings, availability and general enquiries, contact our reservations team.",
        "notice": "Phone, email, social handles and hours are placeholder or sample values.",
    },
}

# (placement, file, alt, caption)
PHOTOS = [
    ("hero", "hero.jpg", "Hotel building with balconies and palm trees", ""),
    ("about", "about.jpg", "Comfortable hotel bedroom", ""),
    ("facilities", "facilities.jpg", "Warmly lit room with garden doors", ""),
    ("gallery", "hero.jpg", "Hotel building with balconies and palm trees", "The hotel"),
    ("gallery", "about.jpg", "Bedroom with dark shutters and soft lighting", "Bedroom"),
    ("gallery", "gallery-03.jpg", "Spacious room with wide windows", "Spacious room"),
    ("gallery", "rooms/deluxe.jpg", "King bedroom with reading lamps", "Deluxe room"),
    ("gallery", "gallery-01.jpg", "Bedside lamp and cushions", "Details"),
    ("gallery", "rooms/twin.jpg", "Room with two beds", "Twin room"),
    ("gallery", "gallery-02.jpg", "Sunlit sitting area", "Sitting area"),
    ("gallery", "rooms/family.jpg", "Large room with sofa", "Family room"),
    ("gallery", "gallery-04.jpg", "Bedroom with timber floor and tall windows", "Bedroom"),
    ("gallery", "rooms/standard.jpg", "Standard room with upholstered headboard", "Standard room"),
]

# Keyed by lower-cased room type name: (size in sq ft, image alt)
ROOMS = {
    "standard": (220, "Standard room with a comfortable bed"),
    "twin": (240, "Twin room with two beds"),
    "deluxe": (300, "Deluxe room with a king bed"),
    "family": (400, "Family room with sofa and large bed"),
}


class Command(BaseCommand):
    help = "Seed hotel info, facilities, policies, page text, photos and room sizes/images"

    def add_arguments(self, parser):
        parser.add_argument("--images-dir", required=True, help="The frontend's public/images folder")

    @transaction.atomic
    def handle(self, *args, images_dir, **options):
        images = Path(images_dir)
        needed = {file for _, file, _, _ in PHOTOS} | {f"rooms/{name}.jpg" for name in ROOMS}
        missing = sorted(file for file in needed if not (images / file).is_file())
        if missing:
            raise CommandError(f"Missing images in {images}: {', '.join(missing)}")

        if not HotelInfo.objects.exists():
            HotelInfo.objects.create(**HOTEL)

        if not Facility.objects.exists():
            for order, (title, description, icon, group) in enumerate(FACILITIES):
                Facility.objects.create(
                    title=title, description=description, icon=icon, group=group, order=order
                )

        if not Policy.objects.exists():
            for order, (title, items) in enumerate(POLICIES):
                Policy.objects.create(title=title, items="\n".join(items), order=order)

        for slug, fields in PAGES.items():
            PageText.objects.get_or_create(slug=slug, defaults=fields)

        if not Photo.objects.exists():
            for order, (placement, file, alt, caption) in enumerate(PHOTOS):
                photo = Photo(placement=placement, alt=alt, caption=caption, order=order)
                with (images / file).open("rb") as source:
                    photo.image.save(Path(file).name, File(source))

        for room_type in RoomType.objects.all():
            key = room_type.name.strip().lower()
            if key not in ROOMS:
                continue
            size, alt = ROOMS[key]
            room_type.size_sqft = room_type.size_sqft or size
            room_type.image_alt = room_type.image_alt or alt
            if not room_type.image:
                with (images / f"rooms/{key}.jpg").open("rb") as source:
                    room_type.image.save(f"{key}.jpg", File(source), save=False)
            room_type.save()

        self.stdout.write(self.style.SUCCESS(
            f"Content ready: {Facility.objects.count()} facilities, {Policy.objects.count()} policies, "
            f"{PageText.objects.count()} pages, {Photo.objects.count()} photos."
        ))
