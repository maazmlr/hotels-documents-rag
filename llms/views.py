import logging

from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from google.genai import errors
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from bookings.serializers import PublicBookingSerializer

from . import chat, gemini
from .models import ChatSession
from .serializers import (
    ChatHistorySerializer,
    ChatRequestSerializer,
    ChatResponseSerializer,
    DetailSerializer,
)

logger = logging.getLogger(__name__)

BUSY = 'The assistant is busy right now. Please try again in a minute.'
UNAVAILABLE = 'The assistant is unavailable right now. Please try again later.'


def _error(detail, http_status):
    return Response({'detail': detail}, status=http_status)


def _discard(session, is_new):
    # A session created for a failed first request would only be an empty row.
    if is_new:
        session.delete()


class ChatView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'chat'

    @extend_schema(
        request=ChatRequestSerializer,
        responses={200: ChatResponseSerializer, 502: DetailSerializer, 503: DetailSerializer},
    )
    def post(self, request):
        serializer = ChatRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        session = ChatSession.objects.filter(pk=data['session_id']).first() if 'session_id' in data else None
        is_new = session is None
        if is_new:
            session = ChatSession.objects.create()

        try:
            answer, booking = chat.reply(session, data['message'])
        except ImproperlyConfigured:
            logger.exception('Chat is not configured')
            _discard(session, is_new)
            return _error(UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
        except errors.APIError as exc:
            logger.exception('Gemini request failed')
            _discard(session, is_new)
            if exc.code in gemini.BUSY_CODES:
                return _error(BUSY, status.HTTP_503_SERVICE_UNAVAILABLE)
            return _error(UNAVAILABLE, status.HTTP_502_BAD_GATEWAY)
        except gemini.TIMEOUT_ERRORS:
            logger.exception('Gemini request timed out')
            _discard(session, is_new)
            return _error(BUSY, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({
            'session_id': session.pk,
            'reply': answer,
            'booking': PublicBookingSerializer(booking).data if booking else None,
        })


class ChatHistoryView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses=ChatHistorySerializer)
    def get(self, request, session_id):
        session = get_object_or_404(ChatSession, pk=session_id)
        return Response(ChatHistorySerializer({
            'session_id': session.pk,
            'messages': session.messages.all(),
        }).data)
