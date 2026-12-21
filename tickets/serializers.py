from rest_framework import serializers
from .models import Ticket, Comment


class TicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ticket
        fields = [
            'id', 'title', 'description', 'status', 'priority',
            'category', 'ai_status',                       # NEW: visible in the API
            'organization', 'assigned_to', 'requester',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'organization', 'assigned_to', 'requester',
            'category', 'ai_status',                       # NEW: only the AI task sets these
            'created_at', 'updated_at',
        ]


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Comment
        fields = ['id', 'ticket', 'author', 'body', 'created_at']
        read_only_fields = ['id', 'ticket', 'author', 'created_at']