from rest_framework import serializers

from .models import Room, RoomType


class RoomTypeSerializer(serializers.ModelSerializer):
    name_display = serializers.CharField(source='get_name_display', read_only=True)
    capacity = serializers.CharField(read_only=True)

    class Meta:
        model = RoomType
        fields = [
            'id',
            'name',
            'name_display',
            'description',
            'bed_configuration',
            'has_private_bathroom',
            'amenities',
            'min_capacity',
            'max_capacity',
            'capacity',
            'size_sqft',
            'image',
            'image_alt',
        ]


class RoomSerializer(serializers.ModelSerializer):
    room_type_name = serializers.CharField(source='room_type.name', read_only=True)
    room_type_label = serializers.CharField(source='room_type.get_name_display', read_only=True)

    class Meta:
        model = Room
        fields = [
            'id',
            'room_number',
            'room_type',
            'room_type_name',
            'room_type_label',
            'floor',
            'price_per_night',
            'status',
        ]
