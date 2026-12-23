import hashlib
import json
import math
import uuid
from datetime import timedelta
from unittest import mock

import httpx2

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from google.genai import errors, types

from content.models import Faq, Facility, HotelInfo, Policy
from bookings.availability import hotel_today
from bookings.models import Booking
from guests.models import Guest
from rooms.models import RatePlan, Room, RoomType, RoomTypeRate

from . import gemini, knowledge, tools
from .models import ChatMessage, ChatSession, KnowledgeChunk

VOCAB = ['parking', 'pool', 'breakfast', 'cancel', 'pets', 'wifi', 'check', 'room']


def fake_vector(text):
    words = text.lower()
    vec = [float(words.count(w)) for w in VOCAB]
    vec.append(0.01)
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


class FakeEmbedder:
    def __init__(self):
        self.calls = []

    def documents(self, texts):
        self.calls.append(list(texts))
        return [fake_vector(t) for t in texts]

    def query(self, text):
        return fake_vector(text)


class KnowledgeTestCase(TestCase):
    def setUp(self):
        self.embedder = FakeEmbedder()
        for name, fn in (('embed_documents', self.embedder.documents), ('embed_query', self.embedder.query)):
            patcher = mock.patch(f'llms.knowledge.gemini.{name}', side_effect=fn)
            patcher.start()
            self.addCleanup(patcher.stop)

        HotelInfo.objects.create(name='Sample Hotel', phone='123', short_description='A nice place.')
        self.parking = Facility.objects.create(title='Free parking', description='Parking for every guest.')
        self.pool = Facility.objects.create(title='Pool', description='Outdoor pool.')
        Policy.objects.create(title='Pets', items='No pets\nService dogs welcome')
        Faq.objects.create(question='Is breakfast included?', answer='Breakfast depends on the plan.')
        self.room = RoomType.objects.create(
            name='double', description='Cosy room.', bed_configuration='1 king', min_capacity=2, max_capacity=2,
        )
        self.plan = RatePlan.objects.create(name='Flexible', cancellation_terms='Cancel 24h before.')
        RoomTypeRate.objects.create(room_type=self.room, rate_plan=self.plan, nightly_rate='9876.00')


class BuildChunksTests(KnowledgeTestCase):
    def test_keys(self):
        keys = set(knowledge.build_chunks())
        self.assertEqual(keys, {
            'hotel:overview', 'hotel:contact',
            f'facility:{self.parking.pk}', f'facility:{self.pool.pk}',
            f'policy:{Policy.objects.get().pk}', f'faq:{Faq.objects.get().pk}',
            f'room_type:{self.room.pk}', f'rate_plan:{self.plan.pk}',
        })

    def test_no_prices(self):
        text = ' '.join(t for _, _, t in knowledge.build_chunks().values())
        self.assertNotIn('9876', text)

    def test_inactive_rate_plan_skipped(self):
        RatePlan.objects.update(is_active=False)
        self.assertNotIn(f'rate_plan:{self.plan.pk}', knowledge.build_chunks())

    def test_policy_rules_are_bullets(self):
        _, _, text = knowledge.build_chunks()[f'policy:{Policy.objects.get().pk}']
        self.assertIn('- No pets', text)


class SyncTests(KnowledgeTestCase):
    def test_add_then_noop(self):
        counts = knowledge.sync_index()
        self.assertEqual(counts['added'], 8)
        self.assertEqual(KnowledgeChunk.objects.count(), 8)
        self.embedder.calls.clear()
        counts = knowledge.sync_index()
        self.assertEqual(counts, {'added': 0, 'updated': 0, 'deleted': 0, 'unchanged': 8})
        self.assertEqual(self.embedder.calls, [])

    def test_edit_reembeds_only_that_row(self):
        knowledge.sync_index()
        self.embedder.calls.clear()
        self.pool.description = 'Heated pool.'
        self.pool.save()
        counts = knowledge.sync_index()
        self.assertEqual(counts['updated'], 1)
        self.assertEqual(len(self.embedder.calls), 1)
        self.assertEqual(len(self.embedder.calls[0]), 1)
        self.assertIn('Heated pool.', KnowledgeChunk.objects.get(key=f'facility:{self.pool.pk}').text)

    def test_removed_row_deleted(self):
        knowledge.sync_index()
        self.pool.delete()
        counts = knowledge.sync_index()
        self.assertEqual(counts['deleted'], 1)
        self.assertFalse(KnowledgeChunk.objects.filter(key=f'facility:{self.pool.pk}').exists())

    def test_model_change_reembeds_all(self):
        knowledge.sync_index()
        with override_settings(GEMINI_EMBED_MODEL='other-model'):
            counts = knowledge.sync_index()
        self.assertEqual(counts['updated'], 8)
        self.assertEqual(set(KnowledgeChunk.objects.values_list('embedding_model', flat=True)), {'other-model'})


class SearchTests(KnowledgeTestCase):
    def setUp(self):
        super().setUp()
        knowledge.sync_index()

    def test_ranking(self):
        results = knowledge.search('parking')
        self.assertEqual(results[0]['key'], f'facility:{self.parking.pk}')
        scores = [r['score'] for r in results]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(set(results[0]), {'key', 'source', 'title', 'text', 'score'})

    def test_min_score_filters(self):
        self.assertEqual(knowledge.search('parking', min_score=0.99)[0]['key'], f'facility:{self.parking.pk}')
        self.assertEqual(knowledge.search('parking', min_score=1.1), [])
        keys = {r['key'] for r in knowledge.search('parking', k=20, min_score=0.9)}
        self.assertIn(f'facility:{self.parking.pk}', keys)
        self.assertNotIn(f'facility:{self.pool.pk}', keys)

    def test_k_limits(self):
        self.assertLessEqual(len(knowledge.search('parking pool room', k=2, min_score=0)), 2)


class SignalTests(KnowledgeTestCase):
    @override_settings(KNOWLEDGE_AUTO_SYNC=True)
    def test_save_schedules_single_sync(self):
        with mock.patch('llms.signals.logger'), mock.patch('llms.knowledge.sync_index') as sync:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                Facility.objects.create(title='Gym', description='x')
                Facility.objects.create(title='Spa', description='y')
                Facility.objects.first().delete()
        self.assertEqual(len(callbacks), 1)
        sync.assert_called_once()

    @override_settings(KNOWLEDGE_AUTO_SYNC=False)
    def test_disabled(self):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            Facility.objects.create(title='Gym', description='x')
        self.assertEqual(callbacks, [])

    @override_settings(KNOWLEDGE_AUTO_SYNC=True)
    def test_failure_is_logged_not_raised(self):
        with mock.patch('llms.knowledge.sync_index', side_effect=RuntimeError('boom')):
            with self.assertLogs('llms.signals', level='ERROR'):
                with self.captureOnCommitCallbacks(execute=True):
                    Facility.objects.create(title='Gym', description='x')


def text_response(text):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role='model', parts=[types.Part(text=text)]),
    )])


def call_response(name, args):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role='model', parts=[
            types.Part(function_call=types.FunctionCall(name=name, args=args)),
        ]),
    )])


def texts(contents):
    return [(c.role, c.parts[0].text) for c in contents if c.parts[0].text]


class ChatTestCase(TestCase):
    def setUp(self):
        cache.clear()
        HotelInfo.objects.create(name='Sample Hotel', location='Lahore', phone='123', email='a@b.pk')
        self.url = '/api/chat/'
        self.search = self.patch_search()

    def patch_generate(self, return_value=None, side_effect=None):
        def wrap(item):
            if isinstance(item, BaseException) or (isinstance(item, type) and issubclass(item, BaseException)):
                return item
            return item if isinstance(item, tuple) else (item, 'model-a')

        kwargs = {}
        if return_value is not None:
            kwargs['return_value'] = wrap(return_value)
        if side_effect is not None:
            kwargs['side_effect'] = (
                [wrap(i) for i in side_effect] if isinstance(side_effect, list) else side_effect
            )
        patcher = mock.patch('llms.chat.gemini.generate', **kwargs)
        generate = patcher.start()
        self.addCleanup(patcher.stop)
        return generate

    def patch_search(self, **kwargs):
        kwargs.setdefault('return_value', [])
        patcher = mock.patch('llms.chat.knowledge.search', **kwargs)
        search = patcher.start()
        self.addCleanup(patcher.stop)
        return search

    def post(self, **body):
        return self.client.post(self.url, body, content_type='application/json')


class ChatApiTests(ChatTestCase):
    def test_plain_answer_creates_session(self):
        generate = self.patch_generate(return_value=text_response('Hello!'))
        response = self.post(message='  Hi  ')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['reply'], 'Hello!')
        session = ChatSession.objects.get(pk=response.json()['session_id'])
        self.assertEqual(
            [(m.role, m.text) for m in session.messages.all()], [('user', 'Hi'), ('model', 'Hello!')],
        )
        config = generate.call_args.args[1]
        self.assertIn('Sample Hotel', config.system_instruction)
        self.assertIn('Lahore', config.system_instruction)

    def test_existing_session_sends_history(self):
        generate = self.patch_generate(side_effect=[text_response('One'), text_response('Two')])
        session_id = self.post(message='first').json()['session_id']
        response = self.post(message='second', session_id=session_id)
        self.assertEqual(response.json()['session_id'], session_id)
        self.assertEqual(
            texts(generate.call_args_list[1].args[0]),
            [('user', 'first'), ('model', 'One'), ('user', 'second')],
        )
        self.assertEqual(ChatMessage.objects.count(), 4)

    def test_unknown_session_makes_new_one(self):
        self.patch_generate(return_value=text_response('Hi'))
        unknown = str(uuid.uuid4())
        response = self.post(message='hello', session_id=unknown)
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.json()['session_id'], unknown)
        self.assertEqual(ChatSession.objects.count(), 1)

    def test_validation(self):
        self.patch_generate(return_value=text_response('Hi'))
        for message in ('', '   ', 'x' * 1001):
            self.assertEqual(self.post(message=message).status_code, 400)
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(ChatMessage.objects.count(), 0)

    def test_rate_limit_error_is_503(self):
        self.patch_generate(side_effect=errors.APIError(429, {'error': {'message': 'quota'}}))
        response = self.post(message='hi')
        self.assertEqual(response.status_code, 503)
        self.assertIn('busy', response.json()['detail'])
        self.assertEqual(ChatMessage.objects.count(), 0)
        self.assertEqual(ChatSession.objects.count(), 0)

    def test_other_api_error_is_502(self):
        self.patch_generate(side_effect=errors.APIError(500, {'error': {'message': 'boom'}}))
        self.assertEqual(self.post(message='hi').status_code, 502)
        self.assertEqual(ChatMessage.objects.count(), 0)

    def test_missing_key_is_503(self):
        self.patch_generate(side_effect=ImproperlyConfigured('no key'))
        self.assertEqual(self.post(message='hi').status_code, 503)


class ChatHistoryTests(ChatTestCase):
    def test_history(self):
        self.patch_generate(return_value=text_response('Hello!'))
        session_id = self.post(message='Hi').json()['session_id']
        response = self.client.get(f'/api/chat/{session_id}/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['session_id'], session_id)
        self.assertEqual([(m['role'], m['text']) for m in body['messages']], [('user', 'Hi'), ('model', 'Hello!')])

    def test_unknown_session_404(self):
        self.assertEqual(self.client.get(f'/api/chat/{uuid.uuid4()}/').status_code, 404)


class ChatToolLoopTests(ChatTestCase):
    def test_tool_round_trip(self):
        generate = self.patch_generate(side_effect=[
            call_response('search_knowledge', {'query': 'parking'}),
            text_response('Yes, free parking.'),
        ])
        hit = {'key': 'k', 'source': 'facility', 'title': 'Free parking', 'text': 'Parking for all.', 'score': 0.9}
        self.search.return_value = [hit]
        response = self.post(message='Do you have parking?')
        self.search.assert_any_call('parking', k=5)
        self.assertEqual(response.json()['reply'], 'Yes, free parking.')

        second = generate.call_args_list[1].args[0]
        self.assertEqual(generate.call_args_list[1].args[2], ['model-a'])
        self.assertEqual(second[1].role, 'model')
        self.assertEqual(second[1].parts[0].function_call.name, 'search_knowledge')
        result = second[2].parts[0].function_response
        self.assertEqual(result.name, 'search_knowledge')
        self.assertEqual(result.response, {'results': [{'title': 'Free parking', 'text': 'Parking for all.'}]})
        # Only the user text and final answer are stored.
        self.assertEqual(ChatMessage.objects.count(), 2)

    def test_unknown_tool_returns_error_dict(self):
        generate = self.patch_generate(side_effect=[call_response('nope', {}), text_response('Sorry.')])
        response = self.post(message='hi')
        self.assertEqual(response.status_code, 200)
        result = generate.call_args_list[1].args[0][2].parts[0].function_response.response
        self.assertIn('error', result)

    def test_tool_exception_does_not_crash(self):
        self.patch_generate(side_effect=[call_response('search_knowledge', {'query': 'x'}), text_response('Ok')])
        self.search.side_effect = RuntimeError('db')
        response = self.post(message='hi')
        self.assertEqual(response.json()['reply'], 'Ok')

    def test_round_limit_gives_fallback(self):
        generate = self.patch_generate(return_value=call_response('search_knowledge', {'query': 'x'}))
        response = self.post(message='hi')
        self.assertEqual(generate.call_count, 5)
        self.assertIn('123', response.json()['reply'])
        self.assertIn('a@b.pk', response.json()['reply'])

    def test_empty_text_gives_fallback(self):
        self.patch_generate(return_value=text_response(''))
        self.assertIn('123', self.post(message='hi').json()['reply'])


class PrefetchTests(ChatTestCase):
    def test_results_attached_to_turn_but_not_stored(self):
        self.search.return_value = [{'title': 'Pool', 'text': 'Open 8-8.'}]
        generate = self.patch_generate(return_value=text_response('Open 8-8.'))
        self.post(message='pool hours?')
        self.search.assert_called_once_with('pool hours?', k=4)
        turn = generate.call_args.args[0][-1]
        self.assertEqual(turn.parts[0].text, 'pool hours?')
        self.assertIn('Pool\nOpen 8-8.', turn.parts[1].text)
        self.assertEqual(
            [(m.role, m.text) for m in ChatMessage.objects.order_by('id')],
            [('user', 'pool hours?'), ('model', 'Open 8-8.')],
        )

    def test_no_results_sends_plain_turn(self):
        generate = self.patch_generate(return_value=text_response('Hi'))
        self.post(message='hello')
        self.assertEqual(len(generate.call_args.args[0][-1].parts), 1)

    def test_prefetch_failure_still_answers(self):
        self.search.side_effect = RuntimeError('embed down')
        generate = self.patch_generate(return_value=text_response('Hi'))
        with self.assertLogs('llms.chat', level='ERROR'):
            response = self.post(message='hello')
        self.assertEqual(response.json()['reply'], 'Hi')
        self.assertEqual(len(generate.call_args.args[0][-1].parts), 1)


class ModelStickinessTests(ChatTestCase):
    def test_round_two_uses_model_of_round_one(self):
        generate = self.patch_generate(side_effect=[
            (call_response('search_knowledge', {'query': 'x'}), 'model-b'),
            (text_response('Done'), 'model-b'),
        ])
        self.post(message='hi')
        self.assertIsNone(generate.call_args_list[0].args[2])
        self.assertEqual(generate.call_args_list[1].args[2], ['model-b'])


@override_settings(GEMINI_CHAT_MODELS=['m1', 'm2'])
class GeminiFallbackTests(TestCase):
    def run_generate(self, side_effect, models=None):
        client = mock.Mock()
        client.models.generate_content.side_effect = side_effect
        with mock.patch('llms.gemini.get_client', return_value=client):
            try:
                return gemini.generate(['c'], None, models), client
            finally:
                self.client_mock = client

    def used(self):
        return [c.kwargs['model'] for c in self.client_mock.models.generate_content.call_args_list]

    def test_first_model_ok(self):
        (response, model), _ = self.run_generate(['r1'])
        self.assertEqual((response, model), ('r1', 'm1'))
        self.assertEqual(self.used(), ['m1'])

    def test_falls_back_on_retryable_codes(self):
        for code in (429, 503, 404):
            with self.subTest(code=code):
                with self.assertLogs('llms.gemini', level='WARNING'):
                    (response, model), _ = self.run_generate([errors.APIError(code, {}), 'r2'])
                self.assertEqual((response, model), ('r2', 'm2'))
                self.assertEqual(self.used(), ['m1', 'm2'])

    def test_timeout_falls_back(self):
        with self.assertLogs('llms.gemini', level='WARNING'):
            (response, model), _ = self.run_generate([httpx2.ReadTimeout('slow'), 'r2'])
        self.assertEqual(model, 'm2')

    def test_non_retryable_error_raises_immediately(self):
        with self.assertRaises(errors.APIError):
            self.run_generate([errors.APIError(400, {}), 'r2'])
        self.assertEqual(self.used(), ['m1'])

    def test_all_fail_reraises_last(self):
        with self.assertLogs('llms.gemini', level='WARNING'):
            with self.assertRaises(errors.APIError) as ctx:
                self.run_generate([errors.APIError(429, {}), errors.APIError(503, {})])
        self.assertEqual(ctx.exception.code, 503)

    def test_explicit_models_override_setting(self):
        self.run_generate(['r'], models=['only'])
        self.assertEqual(self.used(), ['only'])

    def test_client_has_bounded_timeout_and_no_sdk_retries(self):
        with mock.patch('llms.gemini.genai.Client') as client_cls:
            gemini._client.__wrapped__('key')
        options = client_cls.call_args.kwargs['http_options']
        self.assertEqual(options.timeout, 20_000)
        self.assertEqual(options.retry_options.attempts, 1)


class ChatFallbackViewTests(ChatTestCase):
    def test_all_models_busy_is_503(self):
        self.patch_generate(side_effect=errors.APIError(503, {}))
        response = self.post(message='hi')
        self.assertEqual(response.status_code, 503)
        self.assertIn('busy', response.json()['detail'])

    def test_timeout_is_503(self):
        self.patch_generate(side_effect=httpx2.ReadTimeout('slow'))
        self.assertEqual(self.post(message='hi').status_code, 503)


class ToolRegistryTests(TestCase):
    def test_declarations(self):
        names = [d.name for d in tools.declarations().function_declarations]
        self.assertEqual(names, [
            'search_knowledge', 'check_availability', 'get_room_rates', 'prepare_booking', 'confirm_booking',
            'lookup_booking', 'prepare_cancellation', 'confirm_cancellation',
        ])

    def test_search_knowledge_empty(self):
        with mock.patch('llms.tools.knowledge.search', return_value=[]):
            self.assertEqual(tools.call('search_knowledge', {'query': 'x'}), {'results': []})


class BookingToolsTestCase(TestCase):
    def setUp(self):
        self.room_type = RoomType.objects.create(
            name='double', description='d', bed_configuration='b', min_capacity=1, max_capacity=2,
        )
        for number in ('1', '2'):
            Room.objects.create(room_number=number, room_type=self.room_type, price_per_night=5000)
        self.plan = RatePlan.objects.create(
            name='Flexible', board_basis='bed_and_breakfast', cancellation_terms='Free until 48h.',
        )
        RoomTypeRate.objects.create(room_type=self.room_type, rate_plan=self.plan, nightly_rate='12500.00')
        self.check_in = hotel_today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=3)

    def check(self, **overrides):
        args = {'check_in': str(self.check_in), 'check_out': str(self.check_out), 'adults': 2, **overrides}
        return tools.call('check_availability', args)


class CheckAvailabilityToolTests(BookingToolsTestCase):
    def test_happy_path(self):
        result = self.check()
        json.dumps(result)
        self.assertEqual(result['check_in'], str(self.check_in))
        self.assertEqual(result['nights'], 3)
        self.assertEqual((result['adults'], result['children'], result['rooms']), (2, 0, 1))
        self.assertEqual(result['currency'], 'PKR')
        self.assertNotIn('note', result)
        [room] = result['results']
        self.assertEqual(room['room_type_id'], self.room_type.pk)
        self.assertEqual(room['room_type'], 'Double Room')
        self.assertEqual(room['available_rooms'], 2)
        self.assertEqual(room['rate_plans'], [{
            'rate_plan_id': self.plan.pk,
            'name': 'Flexible',
            'board_basis': 'bed_and_breakfast',
            'cancellation_type': 'flexible',
            'cancellation_terms': 'Free until 48h.',
            'nightly_rate': '12500.00',
            'total_price': '37500.00',
        }])

    def test_total_covers_all_rooms(self):
        result = self.check(adults=3, rooms=2)
        self.assertEqual(result['results'][0]['rate_plans'][0]['total_price'], '75000.00')

    def test_past_check_in_is_error_string(self):
        result = self.check(check_in=str(hotel_today() - timedelta(days=1)))
        self.assertEqual(list(result), ['error'])
        self.assertIn('check_in', result['error'])
        self.assertIn('past', result['error'])

    def test_check_out_before_check_in(self):
        result = self.check(check_out=str(self.check_in - timedelta(days=1)))
        self.assertIsInstance(result['error'], str)
        self.assertIn('check_out', result['error'])

    def test_too_many_guests_gives_note(self):
        result = self.check(adults=5)
        self.assertEqual(result['results'], [])
        self.assertIn('No room type fits', result['note'])
        json.dumps(result)

    def test_fully_booked(self):
        guest = Guest.objects.create(full_name='Other', email='other@example.com')
        Booking.objects.create(
            guest=guest, room_type=self.room_type, rate_plan=self.plan, rooms_count=2,
            check_in=self.check_in, check_out=self.check_out,
            nightly_rate=12500, total_price=75000, status=Booking.Status.CONFIRMED,
        )
        result = self.check()
        self.assertEqual(result['results'], [])
        self.assertIn('note', result)

    def test_integer_like_floats_accepted(self):
        result = self.check(adults=2.0, children=0.0, rooms=1.0)
        self.assertNotIn('error', result)
        self.assertEqual(len(result['results']), 1)


class GetRoomRatesToolTests(BookingToolsTestCase):
    def test_rates(self):
        inactive = RatePlan.objects.create(name='Old', is_active=False)
        RoomTypeRate.objects.create(room_type=self.room_type, rate_plan=inactive, nightly_rate=1)
        cheap = RatePlan.objects.create(name='Saver', cancellation_type='non_refundable')
        RoomTypeRate.objects.create(room_type=self.room_type, rate_plan=cheap, nightly_rate='10000.00')
        result = tools.call('get_room_rates', {})
        json.dumps(result)
        self.assertEqual(result['currency'], 'PKR')
        self.assertIn('check_availability', result['note'])
        [room] = result['room_types']
        self.assertEqual(room['room_type'], 'Double Room')
        self.assertEqual(room['capacity'], '1-2')
        self.assertEqual([r['name'] for r in room['rates']], ['Flexible', 'Saver'])
        self.assertEqual(room['rates'][0], {
            'rate_plan_id': self.plan.pk, 'name': 'Flexible', 'board_basis': 'bed_and_breakfast',
            'cancellation_type': 'flexible', 'nightly_rate': '12500.00',
        })

    def test_no_rates(self):
        RoomTypeRate.objects.all().delete()
        self.assertEqual(tools.call('get_room_rates', {})['room_types'], [])


class AvailabilityChatTests(ChatTestCase):
    def test_function_response_contains_results(self):
        room_type = RoomType.objects.create(
            name='double', description='d', bed_configuration='b', min_capacity=1, max_capacity=2,
        )
        Room.objects.create(room_number='1', room_type=room_type, price_per_night=5000)
        plan = RatePlan.objects.create(name='Flexible')
        RoomTypeRate.objects.create(room_type=room_type, rate_plan=plan, nightly_rate='12500.00')
        check_in = hotel_today() + timedelta(days=5)
        generate = self.patch_generate(side_effect=[
            call_response('check_availability', {
                'check_in': str(check_in), 'check_out': str(check_in + timedelta(days=2)), 'adults': 2.0,
            }),
            text_response('We have a Double Room for PKR 25,000.'),
        ])
        response = self.post(message=f'Room for 2 from {check_in} for 2 nights?')
        self.assertEqual(response.json()['reply'], 'We have a Double Room for PKR 25,000.')
        result = generate.call_args_list[1].args[0][2].parts[0].function_response
        self.assertEqual(result.name, 'check_availability')
        self.assertEqual(result.response['results'][0]['room_type'], 'Double Room')
        self.assertEqual(result.response['results'][0]['rate_plans'][0]['total_price'], '25000.00')


class BookingFlowTestCase(BookingToolsTestCase):
    def setUp(self):
        super().setUp()
        self.session = ChatSession.objects.create()
        self.nr_plan = RatePlan.objects.create(
            name='Non-refundable', cancellation_type=RatePlan.CancellationType.NON_REFUNDABLE,
            cancellation_terms='No refunds.',
        )
        RoomTypeRate.objects.create(room_type=self.room_type, rate_plan=self.nr_plan, nightly_rate='10000.00')

    def ctx(self, turn=1):
        self.session.refresh_from_db()
        return tools.ToolContext(session=self.session, turn=turn)

    def booking_args(self, **overrides):
        return {
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'adults': 2,
            'room_type': 'Double Room', 'rate_plan': 'Flexible',
            'full_name': 'Ali Khan', 'email': 'ali@example.com', **overrides,
        }

    def prepare(self, turn=1, **overrides):
        return tools.call('prepare_booking', self.booking_args(**overrides), ctx=self.ctx(turn))

    def confirm(self, turn=2):
        return tools.call('confirm_booking', {}, ctx=self.ctx(turn))

    def make_booking(self, days=10, plan=None, email='ali@example.com', **fields):
        plan = plan or self.plan
        guest, _ = Guest.objects.get_or_create(full_name='Ali Khan', email=email)
        check_in = hotel_today() + timedelta(days=days)
        return Booking.objects.create(**{
            'guest': guest, 'room_type': self.room_type, 'rate_plan': plan, 'rate_plan_name': plan.name,
            'cancellation_type': plan.cancellation_type,
            'check_in': check_in, 'check_out': check_in + timedelta(days=2), 'total_nights': 2,
            'nightly_rate': '12500.00', 'total_price': '25000.00', 'status': Booking.Status.CONFIRMED,
            **fields,
        })

    def pending(self):
        self.session.refresh_from_db()
        return self.session.pending_action


class PrepareBookingTests(BookingFlowTestCase):
    def test_valid_stores_pending_and_summary(self):
        result = self.prepare(phone='0300', special_requests='High floor')
        self.assertEqual(result['status'], 'needs_confirmation')
        summary = result['summary']
        self.assertEqual(summary['room_type'], 'Double Room')
        self.assertEqual(summary['nights'], 3)
        self.assertEqual(summary['nightly_rate'], '12500.00')
        self.assertEqual(summary['total_price'], '37500.00')
        self.assertEqual(summary['guest_name'], 'Ali Khan')
        self.assertEqual(summary['cancellation_terms'], 'Free until 48h.')
        self.assertIn('confirm_booking', result['instruction'])
        pending = self.pending()
        self.assertEqual(pending['type'], 'book')
        self.assertEqual(pending['turn'], 1)
        json.dumps(pending)
        self.assertFalse(Booking.objects.exists())

    def test_invalid_inputs_store_nothing(self):
        RatePlan.objects.create(name='Other')
        cases = [
            {'rate_plan': 'Other'},
            {'adults': 5},
            {'check_in': str(hotel_today() - timedelta(days=1))},
            {'email': 'not-an-email'},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.assertIn('error', self.prepare(**overrides))
                self.assertIsNone(self.pending())

    def test_name_variants_resolve(self):
        cases = [
            {'room_type': 'double room'}, {'room_type': ' DOUBLE '}, {'room_type': 'Double'},
            {'rate_plan': 'flexible'}, {'rate_plan': 'FLEXIBLE'},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                result = self.prepare(**overrides)
                self.assertEqual(result['status'], 'needs_confirmation')
                self.assertEqual(result['summary']['room_type'], 'Double Room')
        for name in ('non refundable', 'Non-refundable', 'non_refundable'):
            with self.subTest(rate_plan=name):
                result = self.prepare(rate_plan=name)
                self.assertEqual(result['summary']['rate_plan'], 'Non-refundable')
                self.assertEqual(self.pending()['data']['rate_plan'], self.nr_plan.pk)

    def test_unknown_names_list_options_and_store_nothing(self):
        result = self.prepare(room_type='Penthouse')
        self.assertIn('Unknown room type "Penthouse"', result['error'])
        self.assertIn('Double Room', result['error'])
        self.assertIsNone(self.pending())
        result = self.prepare(rate_plan='Gold')
        self.assertIn('Unknown rate plan "Gold"', result['error'])
        self.assertIn('Flexible', result['error'])
        self.assertIn('Non-refundable', result['error'])
        self.assertIsNone(self.pending())

    def test_second_room_type_name_books_that_room_type(self):
        twin = RoomType.objects.create(
            name='twin', description='d', bed_configuration='b', min_capacity=1, max_capacity=2,
        )
        Room.objects.create(room_number='9', room_type=twin, price_per_night=5000)
        RoomTypeRate.objects.create(room_type=twin, rate_plan=self.plan, nightly_rate='11000.00')
        result = self.prepare(room_type='Twin Room')
        self.assertEqual(result['summary']['room_type'], 'Twin Room')
        self.assertEqual(self.pending()['data']['room_type'], twin.pk)

    def test_no_rooms_left(self):
        self.make_booking(days=10, check_out=self.check_out, check_in=self.check_in)
        self.make_booking(days=10, check_out=self.check_out, check_in=self.check_in)
        result = self.prepare()
        self.assertIn('error', result)
        self.assertIsNone(self.pending())

    def test_new_prepare_replaces_old(self):
        self.prepare()
        self.prepare(full_name='Sara Ahmed')
        self.assertEqual(self.pending()['data']['guest']['full_name'], 'Sara Ahmed')

    def test_same_prepare_on_reply_turn_keeps_confirmation(self):
        self.prepare(turn=1)
        self.prepare(turn=2)  # model re-prepares on the guest's "yes" turn
        self.assertEqual(self.pending()['turn'], 1)
        self.assertEqual(self.confirm(turn=2)['status'], 'confirmed')

    def test_changed_prepare_needs_new_confirmation(self):
        self.prepare(turn=1)
        self.prepare(turn=2, full_name='Sara Ahmed')
        self.assertEqual(self.pending()['turn'], 2)
        self.assertIn('has not replied', self.confirm(turn=2)['error'])


class ConfirmBookingTests(BookingFlowTestCase):
    def test_refused_in_same_turn(self):
        self.prepare()
        result = self.confirm(turn=1)
        self.assertIn('has not replied', result['error'])
        self.assertFalse(Booking.objects.exists())
        self.assertIsNotNone(self.pending())

    def test_refused_without_pending(self):
        self.assertIn('error', self.confirm())

    def test_refused_wrong_type(self):
        booking = self.make_booking()
        tools.call('prepare_cancellation', {
            'booking_reference': str(booking.booking_reference), 'email': 'ali@example.com',
        }, ctx=self.ctx(1))
        self.assertIn('error', self.confirm())
        self.assertFalse(Booking.objects.filter(status=Booking.Status.CANCELLED).exists())

    def test_refused_when_expired(self):
        self.prepare()
        later = tools.timezone.now() + tools.PENDING_TTL + timedelta(seconds=1)
        with mock.patch('llms.tools.timezone.now', return_value=later):
            result = self.confirm()
        self.assertIn('expired', result['error'])
        self.assertFalse(Booking.objects.exists())
        self.assertIsNone(self.pending())

    def test_success(self):
        self.prepare()
        ctx = self.ctx(2)
        result = tools.call('confirm_booking', {}, ctx=ctx)
        self.assertEqual(result['status'], 'confirmed')
        booking = Booking.objects.get()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(str(booking.total_price), '37500.00')
        self.assertEqual(result['booking']['booking_reference'], str(booking.booking_reference))
        self.assertEqual(ctx.booking, booking)
        self.assertIsNone(self.pending())
        json.dumps(result)

    def test_room_taken_in_between(self):
        self.prepare()
        self.make_booking(check_in=self.check_in, check_out=self.check_out, total_nights=3)
        self.make_booking(check_in=self.check_in, check_out=self.check_out, total_nights=3)
        result = self.confirm()
        self.assertIn('just taken', result['error'])
        self.assertEqual(Booking.objects.count(), 2)
        self.assertIsNone(self.pending())


class LookupBookingTests(BookingFlowTestCase):
    def test_match_is_case_insensitive(self):
        booking = self.make_booking()
        ctx = self.ctx()
        result = tools.call('lookup_booking', {
            'booking_reference': str(booking.booking_reference), 'email': 'ALI@example.com',
        }, ctx=ctx)
        self.assertEqual(result['booking']['booking_reference'], str(booking.booking_reference))
        self.assertEqual(ctx.booking, booking)

    def test_mismatches_share_one_error(self):
        booking = self.make_booking()
        ref = str(booking.booking_reference)
        errors_ = set()
        for args in (
            {'booking_reference': ref, 'email': 'other@example.com'},
            {'booking_reference': 'not-a-uuid', 'email': 'ali@example.com'},
            {'booking_reference': str(uuid.uuid4()), 'email': 'ali@example.com'},
        ):
            ctx = self.ctx()
            result = tools.call('lookup_booking', args, ctx=ctx)
            errors_.add(result['error'])
            self.assertIsNone(ctx.booking)
        self.assertEqual(errors_, {tools.NO_MATCH})


class CancellationTests(BookingFlowTestCase):
    def prepare_cancel(self, booking, turn=1):
        return tools.call('prepare_cancellation', {
            'booking_reference': str(booking.booking_reference), 'email': 'ali@example.com',
        }, ctx=self.ctx(turn))

    def test_flexible_far_out_is_free(self):
        result = self.prepare_cancel(self.make_booking(days=10))
        self.assertEqual(result['summary']['cancellation_outcome'], 'free')
        self.assertNotIn('charge', result['summary'])
        self.assertEqual(self.pending()['type'], 'cancel')

    def test_flexible_within_48h_is_one_night_charge(self):
        result = self.prepare_cancel(self.make_booking(days=1, rooms_count=2))
        self.assertEqual(result['summary']['cancellation_outcome'], 'one_night_charge')
        self.assertEqual(result['summary']['charge'], '25000.00')

    def test_non_refundable_has_no_refund(self):
        result = self.prepare_cancel(self.make_booking(days=10, plan=self.nr_plan))
        self.assertEqual(result['summary']['cancellation_outcome'], 'no_refund')
        self.assertIn('refund', result['summary']['cancellation_text'])
        self.assertIsNotNone(self.pending())

    def test_refuses_cancelled_and_past(self):
        for booking in (
            self.make_booking(status=Booking.Status.CANCELLED),
            self.make_booking(days=-3),
        ):
            with self.subTest(booking=booking):
                self.assertIn('error', self.prepare_cancel(booking))
                self.assertIsNone(self.pending())

    def test_wrong_email_is_refused(self):
        booking = self.make_booking()
        result = tools.call('prepare_cancellation', {
            'booking_reference': str(booking.booking_reference), 'email': 'x@example.com',
        }, ctx=self.ctx())
        self.assertEqual(result, {'error': tools.NO_MATCH})

    def test_confirm_cancels(self):
        booking = self.make_booking()
        self.prepare_cancel(booking)
        ctx = self.ctx(2)
        result = tools.call('confirm_cancellation', {}, ctx=ctx)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['outcome']['kind'], 'free')
        self.assertEqual(result['booking']['status'], 'cancelled')
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertIsNotNone(booking.cancelled_at)
        self.assertEqual(ctx.booking, booking)
        self.assertIsNone(self.pending())

    def test_confirm_refused_in_same_turn(self):
        booking = self.make_booking()
        self.prepare_cancel(booking)
        result = tools.call('confirm_cancellation', {}, ctx=self.ctx(1))
        self.assertIn('has not replied', result['error'])
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_confirm_rechecks_status(self):
        booking = self.make_booking()
        self.prepare_cancel(booking)
        Booking.objects.filter(pk=booking.pk).update(status=Booking.Status.CANCELLED)
        self.assertIn('error', tools.call('confirm_cancellation', {}, ctx=self.ctx(2)))
        self.assertIsNone(self.pending())


class ToolContextTests(BookingFlowTestCase):
    def test_ctx_from_model_args_is_ignored(self):
        fake = tools.ToolContext(session=self.session, turn=99)
        self.prepare()
        # The model tries to smuggle in a ctx that would pass the turn check.
        result = tools.call('confirm_booking', {'ctx': fake}, ctx=self.ctx(1))
        self.assertIn('has not replied', result['error'])

    def test_ctx_not_passed_to_plain_tools(self):
        self.assertEqual(
            tools.call('get_room_rates', {'ctx': 'x'}, ctx=self.ctx())['currency'], 'PKR',
        )


class BookingChatTests(BookingFlowTestCase, ChatTestCase):
    def setUp(self):
        ChatTestCase.setUp(self)
        BookingFlowTestCase.setUp(self)

    def prepare_call(self):
        return call_response('prepare_booking', self.booking_args())

    def test_two_turn_booking(self):
        self.patch_generate(side_effect=[
            self.prepare_call(), text_response('Please confirm.'),
            call_response('confirm_booking', {}), text_response('Booked!'),
        ])
        first = self.post(message='Book it for Ali, ali@example.com').json()
        self.assertIsNone(first['booking'])
        self.assertFalse(Booking.objects.exists())

        second = self.post(message='yes', session_id=first['session_id']).json()
        booking = Booking.objects.get()
        self.assertEqual(second['reply'], 'Booked!')
        self.assertEqual(second['booking']['booking_reference'], str(booking.booking_reference))
        self.assertEqual(second['booking']['status'], 'confirmed')

    def test_prepare_and_confirm_in_same_turn_books_nothing(self):
        generate = self.patch_generate(side_effect=[
            self.prepare_call(), call_response('confirm_booking', {}), text_response('Please confirm.'),
        ])
        body = self.post(message='Book it for Ali, ali@example.com').json()
        self.assertFalse(Booking.objects.exists())
        self.assertIsNone(body['booking'])
        result = generate.call_args_list[2].args[0][-1].parts[0].function_response.response
        self.assertIn('has not replied', result['error'])
