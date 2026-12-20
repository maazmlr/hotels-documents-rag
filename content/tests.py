import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APITestCase

from rooms.models import RoomType

from .management.commands.seed_content import PHOTOS, ROOMS
from .models import Facility, HotelInfo, Photo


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
        self.assertEqual(response.data['photos'], [])

    def test_seeded_content(self):
        self.seed()
        data = self.client.get('/api/content/').json()
        self.assertEqual(data['hotel']['name'], 'The Cove House Karachi')
        self.assertEqual(data['hotel']['languages'], ['English', 'Urdu'])
        self.assertEqual(len(data['hotel']['long_description']), 4)
        self.assertEqual(data['hotel']['total_rooms'], 0)
        self.assertEqual(len(data['facilities']), 8)
        self.assertEqual(data['policies'][0]['items'][0], 'Check-in: 2:00 PM')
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
        self.assertEqual(Facility.objects.count(), 8)
        self.assertEqual(Photo.objects.count(), len(PHOTOS))

    def test_admin_can_edit_seeded_room_type(self):
        self.client.force_login(User.objects.create_superuser('admin', password='x'))
        response = self.client.post(f'/admin/rooms/roomtype/{self.room_type.pk}/change/', {
            'description': 'd', 'bed_configuration': 'b', 'min_capacity': 1, 'max_capacity': 2,
            'size_sqft': 250,
        })
        self.assertEqual(response.status_code, 302)
        self.room_type.refresh_from_db()
        self.assertEqual(self.room_type.size_sqft, 250)
