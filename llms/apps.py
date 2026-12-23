from django.apps import AppConfig


class LlmsConfig(AppConfig):
    name = 'llms'

    def ready(self):
        from . import signals  # noqa: F401
