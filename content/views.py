from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Facility, Faq, HotelInfo, PageText, Photo, Policy
from .serializers import (
    FacilitySerializer,
    FaqSerializer,
    HotelInfoSerializer,
    PageTextSerializer,
    PhotoSerializer,
    PolicySerializer,
    SiteContentSerializer,
)


class SiteContentView(APIView):
    """All descriptive content of the hotel in one response."""

    permission_classes = [AllowAny]

    @extend_schema(responses=SiteContentSerializer)
    def get(self, request):
        hotel = HotelInfo.objects.first()
        context = {'request': request}  # makes image URLs absolute
        return Response({
            'hotel': HotelInfoSerializer(hotel).data if hotel else None,
            'pages': {page.slug: PageTextSerializer(page).data for page in PageText.objects.all()},
            'facilities': FacilitySerializer(Facility.objects.all(), many=True).data,
            'policies': PolicySerializer(Policy.objects.all(), many=True).data,
            'faqs': FaqSerializer(Faq.objects.all(), many=True).data,
            'photos': PhotoSerializer(Photo.objects.all(), many=True, context=context).data,
        })
