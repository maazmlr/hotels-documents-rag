import logging

from django.conf import settings
from google.genai import types

from bookings import availability
from bookings.serializers import AvailabilityQuerySerializer
from rooms.models import RoomTypeRate

from . import knowledge

logger = logging.getLogger(__name__)

_TOOLS = {}


def tool(name, description, parameters):
    """Register a function the model may call. It takes keyword args and returns a dict."""

    def register(fn):
        _TOOLS[name] = {'description': description, 'parameters': parameters, 'fn': fn}
        return fn

    return register


def declarations():
    return types.Tool(function_declarations=[
        types.FunctionDeclaration(
            name=name,
            description=t['description'],
            parameters_json_schema=t['parameters'],
        )
        for name, t in _TOOLS.items()
    ])


def call(name, args):
    entry = _TOOLS.get(name)
    if entry is None:
        return {'error': f'Unknown tool: {name}'}
    try:
        return entry['fn'](**(args or {}))
    except Exception:
        logger.exception('Tool %s failed', name)
        return {'error': 'The tool failed. Try again or answer without it.'}


@tool(
    'search_knowledge',
    'Search the hotel knowledge base (about, contact, facilities, policies, FAQs, room types, '
    'rate plans and cancellation terms). Returns the most relevant passages.',
    {
        'type': 'object',
        'properties': {'query': {'type': 'string', 'description': 'What to look up, in English.'}},
        'required': ['query'],
    },
)
def search_knowledge(query):
    results = knowledge.search(query, k=5)
    return {'results': [{'title': r['title'], 'text': r['text']} for r in results]}


def _money(value):
    return f'{value:.2f}'


def _error_text(errors):
    parts = []
    for field, messages in errors.items():
        if not isinstance(messages, (list, tuple)):
            messages = [messages]
        parts.append(f"{field}: {' '.join(str(m) for m in messages)}")
    return '; '.join(parts)


@tool(
    'check_availability',
    'Check which room types are free for a stay and get exact prices. Needs concrete check-in and '
    'check-out dates (YYYY-MM-DD) and the number of adults; ask the guest for anything missing first. '
    'This is the only source of availability and stay totals. Returns room types with their rate plans, '
    'nightly rate and total price for the whole stay (all rooms), in PKR.',
    {
        'type': 'object',
        'properties': {
            'check_in': {'type': 'string', 'format': 'date', 'description': 'YYYY-MM-DD'},
            'check_out': {'type': 'string', 'format': 'date', 'description': 'YYYY-MM-DD'},
            'adults': {'type': 'integer', 'description': 'Number of adults in total.'},
            'children': {'type': 'integer', 'description': 'Number of children in total. Default 0.'},
            'rooms': {'type': 'integer', 'description': 'Number of rooms wanted. Default 1.'},
        },
        'required': ['check_in', 'check_out', 'adults'],
    },
)
def check_availability(check_in, check_out, adults, children=0, rooms=1):
    serializer = AvailabilityQuerySerializer(data={
        'check_in': check_in, 'check_out': check_out, 'adults': adults, 'children': children, 'rooms': rooms,
    })
    if not serializer.is_valid():
        return {'error': _error_text(serializer.errors)}
    data = serializer.validated_data
    found = availability.search(data['check_in'], data['check_out'], data['adults'], data['children'], data['rooms'])

    result = {
        'check_in': data['check_in'].isoformat(),
        'check_out': data['check_out'].isoformat(),
        'nights': (data['check_out'] - data['check_in']).days,
        'adults': data['adults'],
        'children': data['children'],
        'rooms': data['rooms'],
        'currency': settings.CURRENCY,
        'results': [
            {
                'room_type_id': item['room_type'],
                'room_type': item['room_type_name'],
                'available_rooms': item['available_rooms'],
                'rate_plans': [
                    {
                        'rate_plan_id': plan['id'],
                        'name': plan['name'],
                        'board_basis': plan['board_basis'],
                        'cancellation_type': plan['cancellation_type'],
                        'cancellation_terms': plan['cancellation_terms'],
                        'nightly_rate': _money(plan['nightly_rate']),
                        'total_price': _money(plan['total_price']),
                    }
                    for plan in item['rate_plans']
                ],
            }
            for item in found
        ],
    }
    if not result['results']:
        result['note'] = (
            'No room type fits this party for these dates. '
            'Suggest other dates, more rooms, or fewer guests per room.'
        )
    return result


@tool(
    'get_room_rates',
    'List every room type with its capacity and nightly rate per rate plan, without dates. Use it for '
    'general price questions such as "how much is a room". It does not say whether rooms are free; for '
    'specific dates and stay totals use check_availability.',
    {'type': 'object', 'properties': {}},
)
def get_room_rates():
    rates = (
        RoomTypeRate.objects.filter(rate_plan__is_active=True)
        .select_related('room_type', 'rate_plan')
        .order_by('room_type__min_capacity', 'room_type__name', '-nightly_rate', 'rate_plan_id')
    )
    room_types = {}
    for rate in rates:
        room_type = rate.room_type
        entry = room_types.setdefault(room_type.pk, {
            'room_type_id': room_type.pk,
            'room_type': room_type.get_name_display(),
            'capacity': room_type.capacity,
            'rates': [],
        })
        plan = rate.rate_plan
        entry['rates'].append({
            'rate_plan_id': plan.pk,
            'name': plan.name,
            'board_basis': plan.board_basis,
            'cancellation_type': plan.cancellation_type,
            'nightly_rate': _money(rate.nightly_rate),
        })
    return {
        'currency': settings.CURRENCY,
        'room_types': list(room_types.values()),
        'note': 'Nightly price for one room. Availability depends on dates; use check_availability.',
    }
