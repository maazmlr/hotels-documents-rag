from rest_framework import serializers

from bookings.serializers import PublicBookingSerializer

from .models import ChatMessage


class ChatRequestSerializer(serializers.Serializer):
    message = serializers.CharField(min_length=1, max_length=1000)
    session_id = serializers.UUIDField(required=False)


class ChatResponseSerializer(serializers.Serializer):
    session_id = serializers.UUIDField()
    reply = serializers.CharField()
    booking = PublicBookingSerializer(allow_null=True)


class ChatMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChatMessage
        fields = ['role', 'text', 'created_at']


class ChatHistorySerializer(serializers.Serializer):
    session_id = serializers.UUIDField()
    messages = ChatMessageSerializer(many=True)


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()
