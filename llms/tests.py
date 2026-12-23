import hashlib
import math
from unittest import mock

from django.test import TestCase, override_settings

from content.models import Faq, Facility, HotelInfo, Policy
from rooms.models import RatePlan, RoomType, RoomTypeRate

from . import knowledge
from .models import KnowledgeChunk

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
