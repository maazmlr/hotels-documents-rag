import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from guests.models import Guest
from rooms.models import RatePlan, Room, RoomType, RoomTypeRate

from .availability import hotel_today
from .models import Booking


class BookingApiTestCase(APITestCase):
    def setUp(self):
        cache.clear()  # throttle counters
        self.room_type = RoomType.objects.create(
            name='double', description='d', bed_configuration='b', min_capacity=1, max_capacity=2
        )
        for number in ('1', '2'):
            Room.objects.create(room_number=number, room_type=self.room_type, price_per_night=5000)
        self.plan = RatePlan.objects.create(name='Flexible', cancellation_terms='Free until 48h.')
        RoomTypeRate.objects.create(room_type=self.room_type, rate_plan=self.plan, nightly_rate=5000)
        self.check_in = hotel_today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=3)

    def search(self, **overrides):
        params = {'check_in': self.check_in, 'check_out': self.check_out, 'adults': 2, **overrides}
        return self.client.get('/api/availability/', params)

    def free_rooms(self, **overrides):
        response = self.search(**overrides)
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data['results']
        return results[0]['available_rooms'] if results else 0

    def payload(self, **overrides):
        return {
            'guest': {'full_name': 'Test Guest', 'email': 'guest@example.com'},
            'room_type': self.room_type.pk,
            'rate_plan': self.plan.pk,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'adults': 2,
            **overrides,
        }

    def book(self, **overrides):
        return self.client.post('/api/bookings/', self.payload(**overrides), format='json')


class AvailabilityTests(BookingApiTestCase):
    def existing(self, start=0, end=3, **fields):
        guest = Guest.objects.create(full_name='Other', email='other@example.com')
        return Booking.objects.create(**{
            'guest': guest, 'room_type': self.room_type, 'rate_plan': self.plan,
            'check_in': self.check_in + timedelta(days=start),
            'check_out': self.check_in + timedelta(days=end),
            'nightly_rate': 5000, 'total_price': 5000, 'status': Booking.Status.CONFIRMED,
            **fields,
        })

    def test_prices_the_stay(self):
        response = self.search(rooms=2)
        self.assertEqual(response.data['nights'], 3)
        self.assertEqual(response.data['currency'], 'PKR')
        plan = response.data['results'][0]['rate_plans'][0]
        self.assertEqual(plan['nightly_rate'], '5000.00')
        self.assertEqual(plan['total_price'], '30000.00')

    def test_overlapping_booking_takes_a_room(self):
        self.existing(start=2, end=5)
        self.assertEqual(self.free_rooms(), 1)

    def test_back_to_back_stays_do_not_overlap(self):
        self.existing(start=-3, end=0)
        self.existing(start=3, end=6)
        self.assertEqual(self.free_rooms(), 2)

    def test_consecutive_bookings_only_count_per_night(self):
        self.existing(start=0, end=1)
        self.existing(start=1, end=3)
        self.assertEqual(self.free_rooms(), 1)

    def test_sold_out_returns_empty_results(self):
        self.existing(rooms_count=2)
        response = self.search()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])

    def test_inactive_bookings_do_not_hold_rooms(self):
        self.existing(status=Booking.Status.CANCELLED)
        self.existing(status=Booking.Status.EXPIRED)
        self.existing(status=Booking.Status.PENDING, expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.free_rooms(), 2)

    def test_unexpired_pending_booking_holds_a_room(self):
        self.existing(status=Booking.Status.PENDING, expires_at=timezone.now() + timedelta(hours=1))
        self.assertEqual(self.free_rooms(), 1)

    def test_only_maintenance_rooms_are_removed(self):
        Room.objects.filter(room_number='1').update(status=Room.StatusChoices.MAINTENANCE)
        Room.objects.filter(room_number='2').update(status=Room.StatusChoices.OCCUPIED)
        self.assertEqual(self.free_rooms(), 1)

    def test_over_capacity_is_not_offered(self):
        self.assertEqual(self.free_rooms(adults=3), 0)
        self.assertEqual(self.free_rooms(adults=3, rooms=2), 2)

    def test_inactive_plan_is_not_offered(self):
        RatePlan.objects.update(is_active=False)
        self.assertEqual(self.search().data['results'], [])

    def test_input_limits(self):
        today = hotel_today()
        cases = [
            ({'check_in': today - timedelta(days=1)}, 'check_in'),
            ({'check_out': self.check_in}, 'check_out'),
            ({'check_out': self.check_in + timedelta(days=31)}, 'check_out'),
            ({'adults': 0}, 'adults'),
            ({'adults': 9}, 'adults'),
            ({'children': 7}, 'children'),
            ({'rooms': 0}, 'rooms'),
            ({'rooms': 6}, 'rooms'),
            ({'check_in': 'soon'}, 'check_in'),
        ]
        for params, field in cases:
            with self.subTest(params=params):
                response = self.search(**params)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)


class BookingCreateTests(BookingApiTestCase):
    def test_server_sets_price_and_status(self):
        response = self.book(nightly_rate='1.00', total_price='1.00', status='checked_in')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['nightly_rate'], '5000.00')
        self.assertEqual(response.data['total_price'], '15000.00')
        self.assertEqual(response.data['status'], 'confirmed')
        self.assertEqual(response.data['cancellation_terms'], 'Free until 48h.')
        self.assertNotIn('id', response.data)
        self.assertNotIn('id', response.data['guest'])
        self.assertIsNotNone(Booking.objects.get().confirmed_at)

    def test_sold_out_is_409_and_leaves_no_guest(self):
        self.assertEqual(self.book(rooms_count=2).status_code, 201)
        response = self.book(guest={'full_name': 'Late', 'email': 'late@example.com'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'not_available')
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Guest.objects.count(), 1)

    def test_identical_guest_is_reused(self):
        self.book()
        self.book()
        self.assertEqual(Guest.objects.count(), 1)
        self.assertEqual(Booking.objects.count(), 2)

    def test_validation_errors(self):
        unpriced = RatePlan.objects.create(name='Unpriced')
        cases = [
            ({'adults': 3}, 'adults'),
            ({'rate_plan': unpriced.pk}, 'rate_plan'),
            ({'guest': {'full_name': 'x', 'email': 'nope'}}, 'guest'),
            ({'check_in': str(hotel_today() - timedelta(days=1))}, 'check_in'),
        ]
        for params, field in cases:
            with self.subTest(params=params):
                response = self.book(**params)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)
        self.assertFalse(Guest.objects.exists())


class BookingLookupTests(BookingApiTestCase):
    def lookup(self, reference, email):
        return self.client.post(
            '/api/bookings/lookup/', {'booking_reference': reference, 'email': email}, format='json'
        )

    def test_lookup(self):
        created = self.book().data
        response = self.lookup(created['booking_reference'], 'GUEST@example.com')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, created)

    def test_every_mismatch_looks_the_same(self):
        reference = self.book().data['booking_reference']
        responses = [
            self.lookup(reference, 'someone@example.com'),
            self.lookup(str(uuid.uuid4()), 'guest@example.com'),
            self.lookup('not-a-reference', 'guest@example.com'),
        ]
        for response in responses:
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.data, responses[0].data)

    def test_missing_fields(self):
        response = self.client.post('/api/bookings/lookup/', {}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_lookup_is_rate_limited(self):
        codes = [self.lookup(str(uuid.uuid4()), 'a@example.com').status_code for _ in range(31)]
        self.assertEqual(codes[-1], 429)


class PermissionTests(BookingApiTestCase):
    def urls(self):
        self.book()
        booking, guest = Booking.objects.get(), Guest.objects.get()
        return ['/api/bookings/', f'/api/bookings/{booking.pk}/', '/api/guests/', f'/api/guests/{guest.pk}/']

    def test_anonymous_cannot_read_or_change_records(self):
        bookings, booking, guests, guest = self.urls()
        for method, url in [
            ('get', bookings), ('get', booking), ('put', booking), ('patch', booking), ('delete', booking),
            ('get', guests), ('post', guests), ('get', guest), ('put', guest), ('patch', guest), ('delete', guest),
        ]:
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
        self.assertEqual(Booking.objects.count(), 1)

    def test_staff_can_read_and_update(self):
        urls = self.urls()
        self.client.force_authenticate(User.objects.create_user('staff', is_staff=True))
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.patch(urls[1], {'status': 'cancelled'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Booking.objects.get().total_price, Decimal('15000.00'))
