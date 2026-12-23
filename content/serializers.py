from rest_framework import serializers

from rooms.models import Room

from .models import Facility, Faq, HotelInfo, PageText, Photo, Policy, lines


def paragraphs(text):
    return [part.strip() for part in text.replace('\r\n', '\n').split('\n\n') if part.strip()]


class HotelInfoSerializer(serializers.ModelSerializer):
    long_description = serializers.SerializerMethodField()
    languages = serializers.SerializerMethodField()
    target_guests = serializers.SerializerMethodField()
    total_rooms = serializers.SerializerMethodField()

    class Meta:
        model = HotelInfo
        exclude = ['id']

    def get_long_description(self, hotel) -> list[str]:
        return paragraphs(hotel.long_description)

    def get_languages(self, hotel) -> list[str]:
        return lines(hotel.languages)

    def get_target_guests(self, hotel) -> list[str]:
        return lines(hotel.target_guests)

    def get_total_rooms(self, hotel) -> int:
        return Room.objects.count()


class PageTextSerializer(serializers.ModelSerializer):
    body = serializers.SerializerMethodField()

    class Meta:
        model = PageText
        fields = ['slug', 'title', 'description', 'body', 'notice']

    def get_body(self, page) -> list[str]:
        return paragraphs(page.body)


class FacilitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Facility
        fields = ['title', 'description', 'icon', 'group']


class PolicySerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = Policy
        fields = ['title', 'items']

    def get_items(self, policy) -> list[str]:
        return lines(policy.items)


class FaqSerializer(serializers.ModelSerializer):
    class Meta:
        model = Faq
        fields = ['question', 'answer']


class PhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Photo
        fields = ['placement', 'image', 'alt', 'caption']


class SiteContentSerializer(serializers.Serializer):
    hotel = HotelInfoSerializer(allow_null=True)
    pages = serializers.DictField(child=PageTextSerializer())
    facilities = FacilitySerializer(many=True)
    policies = PolicySerializer(many=True)
    faqs = FaqSerializer(many=True)
    photos = PhotoSerializer(many=True)
