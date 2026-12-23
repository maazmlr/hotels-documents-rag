import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone
from google.genai import types
from rest_framework.renderers import JSONRenderer

from bookings import availability, cancellation
from bookings.models import Booking
from bookings.serializers import (
    AvailabilityQuerySerializer,
    BookingCreateSerializer,
    NotAvailable,
    PublicBookingSerializer,
)
from rooms.models import RatePlan, RoomType, RoomTypeRate

from . import knowledge

logger = logging.getLogger(__name__)

_TOOLS = {}

PENDING_TTL = timedelta(minutes=15)


@dataclass
class ToolContext:
    """The conversation a tool call belongs to. Never built from model arguments."""

    session: Any
    turn: int
    booking: Any = None


def tool(name, description, parameters, needs_ctx=False):
    """Register a function the model may call. It takes keyword args and returns a dict."""

    def register(fn):
        _TOOLS[name] = {'description': description, 'parameters': parameters, 'fn': fn, 'needs_ctx': needs_ctx}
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


def call(name, args, ctx=None):
    entry = _TOOLS.get(name)
    if entry is None:
        return {'error': f'Unknown tool: {name}'}
    kwargs = {k: v for k, v in (args or {}).items() if k != 'ctx'}
    if entry['needs_ctx']:
        kwargs['ctx'] = ctx
    try:
        return entry['fn'](**kwargs)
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


# --- Bookings -------------------------------------------------------------------------------------------------

CONFIRM_INSTRUCTION = (
    'Show this summary to the guest and ask them to confirm. '
    'Call {tool} only after the guest clearly says yes in their next message.'
)
NOT_REPLIED = (
    'The guest has not replied to the summary yet. Do not call more tools: show the summary and ask them '
    'to confirm, then wait for their answer.'
)
NO_MATCH = 'No booking matches that reference and email.'


def _json_safe(data):
    return json.loads(JSONRenderer().render(data))


def _public(booking):
    return _json_safe(PublicBookingSerializer(booking).data)


def _set_pending(ctx, action_type, data, summary):
    # Re-preparing the same request (models often do this on the "yes" turn) keeps the turn the
    # guest was first shown it, so their reply still counts as the confirmation.
    previous = ctx.session.pending_action or {}
    same = previous.get('type') == action_type and previous.get('data') == data
    ctx.session.pending_action = {
        'type': action_type,
        'data': data,
        'summary': summary,
        'turn': previous['turn'] if same else ctx.turn,
        'created_at': previous['created_at'] if same else timezone.now().isoformat(),
    }
    ctx.session.save(update_fields=['pending_action'])


def _clear_pending(ctx):
    ctx.session.pending_action = None
    ctx.session.save(update_fields=['pending_action'])


def _take_pending(ctx, action_type, tool_name):
    """Return (pending, None) when the guest may confirm, else (None, error dict)."""
    pending = ctx.session.pending_action
    if not pending or pending.get('type') != action_type:
        return None, {'error': f'There is nothing to confirm. Call {tool_name} first.'}
    created = datetime.fromisoformat(pending['created_at'])
    if timezone.now() - created > PENDING_TTL:
        _clear_pending(ctx)
        return None, {'error': f'The pending request expired. Call {tool_name} again.'}
    if pending['turn'] >= ctx.turn:
        return None, {'error': NOT_REPLIED}
    return pending, None


def _find_booking(booking_reference, email):
    try:
        reference = uuid.UUID(str(booking_reference).strip())
    except ValueError:
        return None
    return (
        Booking.objects.select_related('guest', 'room_type', 'rate_plan')
        .filter(booking_reference=reference, guest__email__iexact=str(email).strip())
        .first()
    )


def _norm_room(value):
    text = ' '.join(str(value).lower().replace('_', ' ').split())
    return text.removesuffix(' room').strip()


def _norm_plan(value):
    return ' '.join(str(value).lower().replace('-', ' ').replace('_', ' ').split())


def _resolve_room_type(value):
    wanted = _norm_room(value)
    if not wanted:
        return None
    matches = [
        rt for rt in RoomType.objects.all()
        if wanted in (_norm_room(rt.name), _norm_room(rt.get_name_display()))
    ]
    return matches[0] if len(matches) == 1 else None


def _resolve_rate_plan(value, room_type):
    wanted = _norm_plan(value)
    if not wanted:
        return None
    matches = [
        plan for plan in RatePlan.objects.filter(is_active=True)
        if wanted in (
            _norm_plan(plan.name),
            _norm_plan(plan.cancellation_type),
            _norm_plan(plan.get_cancellation_type_display()),
        )
    ]
    if len(matches) > 1:
        offered = set(RoomTypeRate.objects.filter(room_type=room_type, rate_plan__in=matches)
                      .values_list('rate_plan_id', flat=True))
        matches = [plan for plan in matches if plan.pk in offered]
    return matches[0] if len(matches) == 1 else None


@tool(
    'prepare_booking',
    'Step 1 of booking. Validates the stay and guest details and stores them; nothing is booked yet. '
    'Needs the room type and rate plan names exactly as check_availability shows them, and the guest\'s real '
    'full name and email. '
    'Returns a summary to show the guest for confirmation.',
    {
        'type': 'object',
        'properties': {
            'check_in': {'type': 'string', 'format': 'date', 'description': 'YYYY-MM-DD'},
            'check_out': {'type': 'string', 'format': 'date', 'description': 'YYYY-MM-DD'},
            'adults': {'type': 'integer'},
            'children': {'type': 'integer', 'description': 'Default 0.'},
            'rooms': {'type': 'integer', 'description': 'Default 1.'},
            'room_type': {
                'type': 'string',
                'description': 'Room type name exactly as check_availability shows it, e.g. "Double Room".',
            },
            'rate_plan': {
                'type': 'string',
                'description': 'Rate plan name exactly as check_availability shows it, e.g. "Flexible" or "Non-refundable".',
            },
            'full_name': {'type': 'string'},
            'email': {'type': 'string'},
            'phone': {'type': 'string', 'description': 'Optional.'},
            'special_requests': {'type': 'string', 'description': 'Optional.'},
        },
        'required': ['check_in', 'check_out', 'adults', 'room_type', 'rate_plan', 'full_name', 'email'],
    },
    needs_ctx=True,
)
def prepare_booking(check_in, check_out, adults, room_type, rate_plan, full_name, email,
                    children=0, rooms=1, phone='', special_requests='', ctx=None):
    room_type_obj = _resolve_room_type(room_type)
    if room_type_obj is None:
        names = ', '.join(rt.get_name_display() for rt in RoomType.objects.all())
        return {'error': f'Unknown room type "{room_type}". Available: {names}'}
    plan_obj = _resolve_rate_plan(rate_plan, room_type_obj)
    if plan_obj is None:
        names = ', '.join(RatePlan.objects.filter(is_active=True).order_by('name').values_list('name', flat=True))
        return {'error': f'Unknown rate plan "{rate_plan}". Available: {names}'}
    payload = {
        'check_in': check_in,
        'check_out': check_out,
        'adults': adults,
        'children': children,
        'rooms_count': rooms,
        'room_type': room_type_obj.pk,
        'rate_plan': plan_obj.pk,
        'special_requests': special_requests or '',
        'guest': {'full_name': full_name, 'email': email, 'phone': phone or ''},
    }
    serializer = BookingCreateSerializer(data=payload)
    if not serializer.is_valid():
        return {'error': _error_text(serializer.errors)}
    data = serializer.validated_data
    room_type = data['room_type']
    if availability.available_rooms(room_type, data['check_in'], data['check_out']) < data['rooms_count']:
        return {'error': 'Not enough rooms of this type are free for these dates. Check availability again.'}

    plan = data['rate_plan']
    nights = (data['check_out'] - data['check_in']).days
    summary = {
        'room_type': room_type.get_name_display(),
        'rate_plan': plan.name,
        'check_in': data['check_in'].isoformat(),
        'check_out': data['check_out'].isoformat(),
        'nights': nights,
        'adults': data['adults'],
        'children': data['children'],
        'rooms': data['rooms_count'],
        'nightly_rate': _money(data['nightly_rate']),
        'total_price': _money(availability.total_price(data['nightly_rate'], nights, data['rooms_count'])),
        'currency': settings.CURRENCY,
        'cancellation_type': plan.cancellation_type,
        'cancellation_terms': plan.cancellation_terms,
        'guest_name': data['guest']['full_name'],
        'email': data['guest']['email'],
        'phone': data['guest'].get('phone', ''),
        'special_requests': data['special_requests'],
    }
    _set_pending(ctx, 'book', _json_safe(payload), summary)
    return {
        'status': 'needs_confirmation',
        'summary': summary,
        'instruction': CONFIRM_INSTRUCTION.format(tool='confirm_booking'),
    }


@tool(
    'confirm_booking',
    'Step 2 of booking: books the stay prepared by prepare_booking. Only call it after the guest has clearly '
    'agreed to the summary in their latest message.',
    {'type': 'object', 'properties': {}},
    needs_ctx=True,
)
def confirm_booking(ctx=None):
    pending, error = _take_pending(ctx, 'book', 'prepare_booking')
    if error:
        return error
    serializer = BookingCreateSerializer(data=pending['data'])
    if not serializer.is_valid():
        _clear_pending(ctx)
        return {'error': _error_text(serializer.errors)}
    try:
        booking = serializer.save()
    except NotAvailable:
        _clear_pending(ctx)
        return {'error': 'Sorry, that room was just taken. Check availability again and offer other options.'}
    _clear_pending(ctx)
    ctx.booking = booking
    return {'status': 'confirmed', 'booking': _public(booking)}


@tool(
    'lookup_booking',
    'Look up a booking. Needs both the booking reference and the email used for the booking.',
    {
        'type': 'object',
        'properties': {'booking_reference': {'type': 'string'}, 'email': {'type': 'string'}},
        'required': ['booking_reference', 'email'],
    },
    needs_ctx=True,
)
def lookup_booking(booking_reference, email, ctx=None):
    booking = _find_booking(booking_reference, email)
    if booking is None:
        return {'error': NO_MATCH}
    ctx.booking = booking
    return {'booking': _public(booking)}


@tool(
    'prepare_cancellation',
    'Step 1 of cancelling. Needs the booking reference and email. Nothing is cancelled yet; returns the '
    'cancellation outcome (free, one-night charge or no refund) to show the guest for confirmation.',
    {
        'type': 'object',
        'properties': {'booking_reference': {'type': 'string'}, 'email': {'type': 'string'}},
        'required': ['booking_reference', 'email'],
    },
    needs_ctx=True,
)
def prepare_cancellation(booking_reference, email, ctx=None):
    booking = _find_booking(booking_reference, email)
    if booking is None:
        return {'error': NO_MATCH}
    try:
        cancellation.ensure_cancellable(booking)
    except cancellation.CannotCancel as exc:
        return {'error': str(exc)}
    outcome = cancellation.cancellation_outcome(booking)
    summary = {
        'booking_reference': str(booking.booking_reference),
        'room_type': booking.room_type.get_name_display(),
        'check_in': booking.check_in.isoformat(),
        'check_out': booking.check_out.isoformat(),
        'total_price': _money(booking.total_price),
        'currency': settings.CURRENCY,
        'cancellation_outcome': outcome.kind,
        'cancellation_text': outcome.text,
    }
    if outcome.charge:
        summary['charge'] = _money(outcome.charge)
    _set_pending(ctx, 'cancel', {'booking_reference': str(booking.booking_reference), 'email': email}, summary)
    return {
        'status': 'needs_confirmation',
        'summary': summary,
        'instruction': CONFIRM_INSTRUCTION.format(tool='confirm_cancellation'),
    }


@tool(
    'confirm_cancellation',
    'Step 2 of cancelling: cancels the booking prepared by prepare_cancellation. Only call it after the guest '
    'has clearly agreed in their latest message.',
    {'type': 'object', 'properties': {}},
    needs_ctx=True,
)
def confirm_cancellation(ctx=None):
    pending, error = _take_pending(ctx, 'cancel', 'prepare_cancellation')
    if error:
        return error
    booking = _find_booking(pending['data']['booking_reference'], pending['data']['email'])
    if booking is None:
        _clear_pending(ctx)
        return {'error': NO_MATCH}
    try:
        outcome = cancellation.cancel(booking)
    except cancellation.CannotCancel as exc:
        _clear_pending(ctx)
        return {'error': str(exc)}
    _clear_pending(ctx)
    ctx.booking = booking
    return {'status': 'cancelled', 'booking': _public(booking), 'outcome': outcome.as_dict()}
