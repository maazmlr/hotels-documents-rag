import uuid

from django.contrib.postgres.fields import ArrayField
from django.db import models


class KnowledgeChunk(models.Model):
    """One embedded piece of hotel knowledge, rebuilt from the content and rooms apps."""

    key = models.CharField(max_length=100, unique=True)
    source = models.CharField(max_length=30)
    title = models.CharField(max_length=200)
    text = models.TextField()
    text_hash = models.CharField(max_length=64)
    embedding_model = models.CharField(max_length=100)
    embedding = ArrayField(models.FloatField())
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['key']

    def __str__(self):
        return self.key


class ChatSession(models.Model):
    """One visitor conversation. Identified by an unguessable id kept by the frontend."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # A booking or cancellation the guest still has to confirm in a later turn.
    pending_action = models.JSONField(null=True, blank=True)

    def __str__(self):
        return str(self.id)


class ChatMessage(models.Model):
    """The user's text or the model's final answer. Tool calls are not stored."""

    class Role(models.TextChoices):
        USER = 'user'
        MODEL = 'model'

    session = models.ForeignKey(ChatSession, on_delete=models.CASCADE, related_name='messages')
    role = models.CharField(max_length=10, choices=Role.choices)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.role}: {self.text[:50]}'
