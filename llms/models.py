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
