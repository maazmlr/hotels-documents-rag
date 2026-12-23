import math
from functools import lru_cache

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from google import genai
from google.genai import types

BATCH_SIZE = 50


@lru_cache(maxsize=1)
def _client(api_key):
    return genai.Client(api_key=api_key)


def get_client():
    if not settings.GEMINI_API_KEY:
        raise ImproperlyConfigured('GEMINI_API_KEY is not set.')
    return _client(settings.GEMINI_API_KEY)


def _normalize(vector):
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else list(vector)


def _embed(texts, task_type):
    config = types.EmbedContentConfig(
        task_type=task_type,
        output_dimensionality=settings.GEMINI_EMBED_DIM,
    )
    vectors = []
    for i in range(0, len(texts), BATCH_SIZE):
        response = get_client().models.embed_content(
            model=settings.GEMINI_EMBED_MODEL,
            contents=texts[i:i + BATCH_SIZE],
            config=config,
        )
        vectors.extend(_normalize(e.values) for e in response.embeddings)
    return vectors


def embed_documents(texts):
    return _embed(texts, 'RETRIEVAL_DOCUMENT') if texts else []


def embed_query(text):
    return _embed([text], 'RETRIEVAL_QUERY')[0]
