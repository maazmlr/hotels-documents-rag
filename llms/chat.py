import logging

from django.db import transaction
from google.genai import types

from bookings.availability import hotel_today
from content.models import HotelInfo

from . import gemini, knowledge, tools
from .models import ChatMessage

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 10
PREFETCH_K = 4
MAX_ROUNDS = 5

SYSTEM_INSTRUCTION = """\
You are the virtual concierge of {name} in {location}.
Today's date is {today} (hotel time, Asia/Karachi).

Rules:
- Only answer questions about the hotel, its rooms, facilities, policies, location and bookings.
- Hotel information may already be attached to the user's message; if it answers the question, answer directly without calling search_knowledge.
- Otherwise, for anything factual about the hotel, call search_knowledge first and answer only from what the tools return.
- Never invent facts, prices or availability.
- Prices, totals and availability must come only from check_availability or get_room_rates. Prices are in PKR; show them like "PKR 12,500".
- Use get_room_rates for general price questions without dates. To check availability you need the check-in date, the check-out date and the number of adults (children default to 0, rooms to 1). Never assume the number of adults: if the guest has not said, ask before calling check_availability. Ask for whatever else is missing. If a party is too big for one room, check again with more rooms.
- Turn relative dates ("this weekend", "next Friday", "15 to 18 Jan") into YYYY-MM-DD using today's date. If the year is missing, use the next upcoming date.
- When showing options, list each room type with its rate plans, the nightly rate, the total for the stay and the cancellation type. Mention that availability can change until the booking is made.
- Do not offer to book yet. If the guest wants to book, tell them to use the booking page or contact reservations.
- If the tools do not have the answer, say you do not have that information and give the phone {phone} and the email {email}.
- Politely decline unrelated topics.
- Reply in the user's language (English or Urdu, including Roman Urdu).
- Keep answers short and friendly. Use plain text with simple lists, no markdown headings.
"""

FALLBACK = (
    "Sorry, I couldn't put an answer together just now. "
    'Please contact the hotel directly on {phone} or at {email}.'
)


def _hotel():
    hotel = HotelInfo.objects.first()
    return {
        'name': hotel.name if hotel else 'the hotel',
        'location': (hotel.location if hotel else '') or 'Pakistan',
        'phone': (hotel.phone if hotel else '') or 'the front desk',
        'email': (hotel.email if hotel else '') or 'the hotel email',
    }


def _system_instruction(hotel):
    return SYSTEM_INSTRUCTION.format(today=hotel_today().isoformat(), **hotel)


def _content(role, text):
    return types.Content(role=role, parts=[types.Part(text=text)])


def _history(session):
    recent = list(session.messages.order_by('-created_at', '-id')[:HISTORY_LIMIT])
    return [_content(m.role, m.text) for m in reversed(recent)]


def _user_turn(user_text):
    parts = [types.Part(text=user_text)]
    try:
        hits = knowledge.search(user_text, k=PREFETCH_K)
    except Exception:
        logger.exception('Knowledge prefetch failed')
        hits = []
    if hits:
        blocks = '\n\n'.join(f"{h['title']}\n{h['text']}" for h in hits)
        parts.append(types.Part(text=f'Hotel information that may help (from search_knowledge):\n\n{blocks}'))
    return types.Content(role='user', parts=parts)


def _run_calls(function_calls):
    parts = [
        types.Part.from_function_response(name=fc.name, response=tools.call(fc.name, dict(fc.args or {})))
        for fc in function_calls
    ]
    return types.Content(role='user', parts=parts)


def reply(session, user_text):
    hotel = _hotel()
    contents = _history(session) + [_user_turn(user_text)]
    config = types.GenerateContentConfig(
        system_instruction=_system_instruction(hotel),
        tools=[tools.declarations()],
        # Gemini 3 models think by default; LOW keeps answers fast and within the request timeout.
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    answer = ''
    models = None
    for _ in range(MAX_ROUNDS):
        response, model = gemini.generate(contents, config, models)
        # Thought signatures are model-specific: stay on the model that answered.
        models = [model]
        if not response.function_calls:
            answer = (response.text or '').strip()
            break
        contents.append(response.candidates[0].content)
        contents.append(_run_calls(response.function_calls))
    answer = answer or FALLBACK.format(phone=hotel['phone'], email=hotel['email'])

    with transaction.atomic():
        ChatMessage.objects.create(session=session, role=ChatMessage.Role.USER, text=user_text)
        ChatMessage.objects.create(session=session, role=ChatMessage.Role.MODEL, text=answer)
        session.save(update_fields=['updated_at'])
    return answer
