import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APITestCase

from rooms.models import RoomType

from .management.commands.seed_content import (
    EXTRA_FACILITIES,
    EXTRA_POLICIES,
    FACILITIES,
    FAQS,
    PHOTOS,
    POLICIES,
    ROOMS,
)
from .models import Facility, Faq, HotelInfo, Photo, Policy


class SiteContentTests(APITestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory()
        images = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.addCleanup(images.cleanup)
        override = override_settings(MEDIA_ROOT=media.name)
        override.enable()
        self.addCleanup(override.disable)

        self.images = Path(images.name)
        (self.images / 'rooms').mkdir()
        for file in {photo[1] for photo in PHOTOS} | {f'rooms/{name}.jpg' for name in ROOMS}:
            (self.images / file).write_bytes(b'image')

        self.room_type = RoomType.objects.create(
            name='Standard', description='d', bed_configuration='b', min_capacity=1, max_capacity=2
        )

    def seed(self):
        call_command('seed_content', images_dir=str(self.images), stdout=StringIO())

    def test_empty_database(self):
        response = self.client.get('/api/content/')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['hotel'])
        self.assertEqual(response.data['faqs'], [])
        self.assertEqual(response.data['photos'], [])

    def test_seeded_content(self):
        self.seed()
        data = self.client.get('/api/content/').json()
        self.assertEqual(data['hotel']['name'], 'The Cove House Karachi')
        self.assertEqual(data['hotel']['languages'], ['English', 'Urdu'])
        self.assertEqual(len(data['hotel']['long_description']), 4)
        self.assertEqual(data['hotel']['total_rooms'], 0)
        self.assertEqual(len(data['facilities']), len(FACILITIES) + len(EXTRA_FACILITIES))
        self.assertEqual(data['policies'][0]['items'][0], 'Check-in: 2:00 PM')
        self.assertEqual(len(data['policies']), len(POLICIES) + len(EXTRA_POLICIES))
        self.assertEqual(len(data['faqs']), len(FAQS))
        self.assertEqual(data['faqs'][0].keys(), {'question', 'answer'})
        self.assertEqual(set(data['pages']), {'home', 'about', 'rooms', 'facilities', 'gallery', 'contact'})
        self.assertTrue(data['photos'][0]['image'].startswith('http://testserver/media/photos/'))

    def test_room_type_has_size_and_image(self):
        self.seed()
        data = self.client.get(f'/api/room-types/{self.room_type.pk}/').json()
        self.assertEqual(data['name'], 'Standard')
        self.assertEqual(data['capacity'], '1-2')
        self.assertEqual(data['size_sqft'], 220)
        self.assertTrue(data['image'].startswith('http://testserver/media/rooms/'))

    def test_reseeding_keeps_edits_and_adds_nothing(self):
        self.seed()
        HotelInfo.objects.update(phone='+92 21 1111111')
        RoomType.objects.update(size_sqft=999)
        self.seed()
        self.assertEqual(HotelInfo.objects.get().phone, '+92 21 1111111')
        self.assertEqual(RoomType.objects.get().size_sqft, 999)
        self.assertEqual(Facility.objects.count(), len(FACILITIES) + len(EXTRA_FACILITIES))
        self.assertEqual(Policy.objects.count(), len(POLICIES) + len(EXTRA_POLICIES))
        self.assertEqual(Faq.objects.count(), len(FAQS))
        self.assertEqual(Photo.objects.count(), len(PHOTOS))

    def test_extras_added_to_previously_seeded_database(self):
        Facility.objects.create(title='Old facility', description='d')
        Policy.objects.create(title='Old policy', items='rule')
        self.seed()
        self.assertEqual(Facility.objects.count(), 1 + len(EXTRA_FACILITIES))
        self.assertEqual(Policy.objects.count(), 1 + len(EXTRA_POLICIES))
        self.assertTrue(Facility.objects.filter(title='Parking', order__gte=100).exists())
        self.assertTrue(Policy.objects.filter(title='Pets').exists())
        self.assertEqual(Faq.objects.count(), len(FAQS))

    def test_extras_are_not_duplicated_and_keep_edits(self):
        self.seed()
        Faq.objects.filter(question=FAQS[0][0]).update(answer='Edited')
        self.seed()
        self.assertEqual(Faq.objects.count(), len(FAQS))
        self.assertEqual(Faq.objects.get(question=FAQS[0][0]).answer, 'Edited')
        self.assertEqual(Facility.objects.filter(title='Parking').count(), 1)
        self.assertEqual(Policy.objects.filter(title='Pets').count(), 1)

    def test_admin_can_edit_seeded_room_type(self):
        self.client.force_login(User.objects.create_superuser('admin', password='x'))
        response = self.client.post(f'/admin/rooms/roomtype/{self.room_type.pk}/change/', {
            'description': 'd', 'bed_configuration': 'b', 'min_capacity': 1, 'max_capacity': 2,
            'size_sqft': 250,
        })
        self.assertEqual(response.status_code, 302)
        self.room_type.refresh_from_db()
        self.assertEqual(self.room_type.size_sqft, 250)
