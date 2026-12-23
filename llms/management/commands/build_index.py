from django.core.management.base import BaseCommand

from llms.knowledge import sync_index
from llms.models import KnowledgeChunk


class Command(BaseCommand):
    help = 'Sync the knowledge index with the hotel content.'

    def add_arguments(self, parser):
        parser.add_argument('--rebuild', action='store_true', help='Delete all chunks first.')

    def handle(self, *args, **options):
        if options['rebuild']:
            KnowledgeChunk.objects.all().delete()
        counts = sync_index()
        self.stdout.write(', '.join(f'{k}: {v}' for k, v in counts.items()))
