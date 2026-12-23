import importlib
import logging
import math
from functools import lru_cache

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from google import genai
from google.genai import errors, types

logger = logging.getLogger(__name__)

# The SDK uses whichever of httpx2 / httpx is installed (httpx2 here).
TIMEOUT_ERRORS = ()
for _name in ('httpx2', 'httpx'):
    try:
        TIMEOUT_ERRORS += (importlib.import_module(_name).TimeoutException,)
    except ImportError:
        pass

BATCH_SIZE = 50
REQUEST_TIMEOUT_MS = 20_000
FALLBACK_CODES = (429, 503, 504, 404)
BUSY_CODES = (429, 503, 504)


@lru_cache(maxsize=1)
def _client(api_key):
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=REQUEST_TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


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


def generate(contents, config, models=None):
    """Try each model in order; return (response, model that answered)."""
    models = list(models or settings.GEMINI_CHAT_MODELS)
    for i, model in enumerate(models):
        try:
            response = get_client().models.generate_content(model=model, contents=contents, config=config)
        except errors.APIError as exc:
            if exc.code not in FALLBACK_CODES or i == len(models) - 1:
                raise
            logger.warning('Gemini model %s failed with %s, trying the next one', model, exc.code)
        except TIMEOUT_ERRORS:
            if i == len(models) - 1:
                raise
            logger.warning('Gemini model %s timed out, trying the next one', model)
        else:
            return response, model
