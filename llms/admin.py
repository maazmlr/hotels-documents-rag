from django.contrib import admin

from .models import ChatMessage, ChatSession, KnowledgeChunk


@admin.register(KnowledgeChunk)
class KnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = ('key', 'source', 'title', 'updated_at')
    list_filter = ('source',)
    search_fields = ('title', 'text')
    readonly_fields = ('key', 'source', 'title', 'text', 'text_hash', 'embedding_model', 'embedding', 'updated_at')

    def has_add_permission(self, request):
        return False


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    extra = 0
    can_delete = False
    readonly_fields = ('role', 'text', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ChatSession)
class ChatSessionAdmin(admin.ModelAdmin):
    list_display = ('id', 'created_at', 'updated_at')
    readonly_fields = ('id', 'created_at', 'updated_at')
    inlines = [ChatMessageInline]

    def has_add_permission(self, request):
        return False
