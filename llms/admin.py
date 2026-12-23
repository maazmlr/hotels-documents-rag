from django.contrib import admin

from .models import KnowledgeChunk


@admin.register(KnowledgeChunk)
class KnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = ('key', 'source', 'title', 'updated_at')
    list_filter = ('source',)
    search_fields = ('title', 'text')
    readonly_fields = ('key', 'source', 'title', 'text', 'text_hash', 'embedding_model', 'embedding', 'updated_at')

    def has_add_permission(self, request):
        return False
