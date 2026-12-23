import logging

from django.conf import settings
from django.db import connection, transaction
from django.db.models.signals import post_delete, post_save

from content.models import Faq, Facility, HotelInfo, PageText, Policy
from rooms.models import RatePlan, RoomType

logger = logging.getLogger(__name__)
SOURCES = (HotelInfo, Facility, Policy, Faq, PageText, RoomType, RatePlan)


def _run_sync():
    from .knowledge import sync_index

    try:
        sync_index()
    except Exception:
        logger.exception('Knowledge index sync failed')


def _already_queued():
    return any(entry[1] is _run_sync for entry in connection.run_on_commit)


def schedule_sync(sender, **kwargs):
    """Queue one sync per transaction, however many rows were saved."""
    if not settings.KNOWLEDGE_AUTO_SYNC or _already_queued():
        return
    try:
        transaction.on_commit(_run_sync)
    except Exception:
        logger.exception('Could not schedule knowledge index sync')


for model in SOURCES:
    post_save.connect(schedule_sync, sender=model, dispatch_uid=f'knowledge_save_{model.__name__}')
    post_delete.connect(schedule_sync, sender=model, dispatch_uid=f'knowledge_delete_{model.__name__}')
