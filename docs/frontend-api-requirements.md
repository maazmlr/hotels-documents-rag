# Frontend API Requirements

Purpose: Track backend API dependencies identified during frontend development.

## Status

- PENDING: Requirement identified.
- IN_PROGRESS: Backend implementation started.
- READY_FOR_INTEGRATION: Backend contract and endpoint verified.
- INTEGRATED: Frontend integration completed and tested.
- BLOCKED: Requires clarification or another dependency.

## Rules

1. Check existing Django endpoints before requesting new ones.
2. Do not duplicate existing API requirements.
3. Never present proposed endpoints as implemented endpoints.
4. Mark unknown details as TO BE CONFIRMED.
5. Backend contracts must be verified before integration.
6. Update existing entries when requirements change.

---

## API-001: Room types list

Status: INTEGRATED (verified against live backend, 2026-12-11)

Feature: Rooms page, room preview on the home page, room detail page.
Purpose: Show the room types the hotel sells, with Django as the source of truth for name, description, bed, capacity and amenities.

Method: GET

Endpoint: `/api/room-types/`

Authentication: None (AllowAny).

Query parameters: None used. Standard DRF `?page=` pagination applies (PAGE_SIZE 10); 4 room types currently fit on one page, and the client follows `next` regardless.

Expected response (verified):
`{count, next, previous, results: RoomType[]}` where RoomType is
`{id: number, name: string, name_display: string, description: string, bed_configuration: string, has_private_bathroom: boolean, amenities: string (comma-separated), min_capacity: number, max_capacity: number, capacity: string (e.g. "1-2")}`.
Live data: id 1 Standard, id 2 Deluxe, id 3 Twin, id 4 Family.

Error handling: Frontend shows a "Rooms are temporarily unavailable" state on any network or non-2xx failure.

Frontend usage: `lib/api/rooms.ts` (`getRoomTypes`, `getRoomCatalog`), server-side only via `lib/api/django.ts`. Types in `types/api.ts`.

Backend verification:
- Serializer fields checked in `rooms/serializers.py`; response checked with curl against http://127.0.0.1:8000.

Notes:
- **Added 2026-12-11 (not yet used by the frontend):** each RoomType also has `size_sqft: number | null`, `image: string (absolute URL) | null` and `image_alt: string`. These can replace `roomExtras` in `content/site.ts`.
- Data mismatch with hotel content: Django Standard bed is "1 Double Bed", hotel content says "1 Queen Bed". Frontend shows Django's value. Backend/hotel owner to reconcile.
- Amenities are one comma-separated string, not a list; frontend splits on commas. A structured list would be more robust (nice to have, not blocking).
- The frontend still reads room size and images from `content/site.ts`, keyed by lower-cased `name`.

---

## API-002: Room type detail

Status: INTEGRATED (verified against live backend, 2026-12-11)

Feature: `/rooms/[id]` page.
Purpose: Show one room type.

Method: GET

Endpoint: `/api/room-types/{id}/`

Authentication: None.

Path parameters:
- `id`: room type id (integer).

Expected response (verified): a single RoomType object, same fields as API-001.

Validation: Unknown id returns 404 (DRF default `{"detail": "..."}`). Frontend only calls this for numeric ids and maps 404 to `notFound()`.

Error handling: 404 shows the site not-found page; other failures show "Rooms are temporarily unavailable".

Frontend usage: `lib/api/rooms.ts` (`getRoomType`, `getRoomCatalogItem`).

Backend verification:
- Verified with curl for ids 1-4. Django returns 404 for id 999 (curl).

---

## API-003: Rooms list (physical rooms and nightly rates)

Status: INTEGRATED (verified against live backend, 2026-12-11)

Feature: "From PKR X / night" label on room cards and room detail.
Purpose: Display-only lowest nightly rate per room type. Never used for booking totals or availability.

Method: GET

Endpoint: `/api/rooms/`

Authentication: None.

Query parameters:
- `?page=N`. Pagination PAGE_SIZE 10; 20 rooms span 2 pages. The client follows `next` until exhausted. No server-side filter by room type or status, so all rooms are fetched and reduced in the frontend.

Expected response (verified):
`{count, next, previous, results: Room[]}`; Room is
`{id: number, room_number: string, room_type: number (room type id), room_type_name: string, room_type_label: string, floor: number, price_per_night: string (decimal, e.g. "5000.00"), status: string (e.g. "available")}`.

Error handling: If this call fails, room types still render with "Rate on request".

Frontend usage: `lib/api/rooms.ts` (`getRooms`, `lowestRateByType`).

Backend verification:
- Serializer checked; first page checked with curl (count 20).

Notes:
- `status` here is room housekeeping/inventory status, not date availability. The frontend does not infer availability from it.
- The frontend's "from" rate includes every room regardless of `status`. A per-type `min_price` computed by Django is preferred and would remove the need to fetch every room (optional).
- Pagination assumption: the frontend follows `next` but rebuilds each request on its configured `DJANGO_API_URL` origin using only the `/api/...` path and query from `next`. A `next` link whose path is not under `/api/`, or more than 50 pages, is treated as an error.
- **Changed:** booking prices now come from rate plan prices (API-005), not from `price_per_night`. The seeded Non-refundable rate is 10% below this "from" price, and editing a rate in Django admin does not change `price_per_night`.

---

## API-004: Availability search

Status: READY_FOR_INTEGRATION (2026-12-11)

Feature: Booking step "Room" (dates + occupancy -> bookable room types).
Purpose: Return which room types can be booked for a stay, so the frontend never computes availability.

Method: GET

Endpoint: `/api/availability/`

Authentication: None. Rate limited to 120 requests/minute (see API-008).

Query parameters:
- `check_in`, `check_out` (YYYY-MM-DD, required)
- `adults` (1-8, required)
- `children` (0-6, default 0)
- `rooms` (1-5, default 1). Note: booking creation calls this `rooms_count`.

Response 200 (not paginated):
```json
{
  "check_in": "2027-01-10",
  "check_out": "2027-01-13",
  "nights": 3,
  "currency": "PKR",
  "results": [
    {
      "room_type": 2,
      "room_type_name": "Deluxe",
      "available_rooms": 4,
      "rate_plans": [
        {
          "id": 1,
          "name": "Flexible",
          "board_basis": "room_only",
          "cancellation_type": "flexible",
          "cancellation_terms": "Free cancellation up to 48 hours before check-in.",
          "nightly_rate": "7500.00",
          "total_price": "22500.00",
          "currency": "PKR"
        }
      ]
    }
  ]
}
```
`nightly_rate` is per room; `total_price` covers all nights and all requested rooms. Amounts are decimal strings. Nothing bookable: 200 with `results: []`.

Validation: check-in not before today (Asia/Karachi), check-out after check-in, at most 30 nights. A room type is listed only if enough rooms are free on every night, `min_capacity * rooms <= adults + children <= max_capacity * rooms`, and it has an active priced rate plan.

Error handling: 400 `{field: [messages]}`; 429 when rate limited.

Frontend usage: Not integrated yet. Replace the stub body of `searchAvailability` in `lib/api/availability.ts` and align `AvailabilityResult` in `types/booking.ts`.

Backend verification:
- `bookings/availability.py`, `bookings/views.py` (`AvailabilityView`). Tests in `bookings/tests.py`; success and 400 responses checked with curl.

Notes: Rooms in `maintenance` are excluded. `occupied` and `reserved` describe today and do not block future dates; only bookings do.

---

## API-005: Rate plans with pricing

Status: READY_FOR_INTEGRATION (2026-12-11)

Feature: Booking step "Rate".
Purpose: Expose rate plans and the price for a stay; Django calculates all amounts.

Method / Endpoint: No separate endpoint. Rate plans are nested in each result of API-004 (`rate_plans`).

Frontend usage: Not integrated yet. Align `RatePlanOption` in `types/booking.ts`.

Backend verification:
- `RoomTypeRate` model (one price per room type and plan), editable in Django admin. Initial data from `python manage.py seed_rate_plans`.

Notes:
- The seeded prices and terms are **sample values** for the hotel owner to confirm: Flexible equals the room price, Non-refundable is 10% lower.
- Taxes and fees are not modelled; TO BE CONFIRMED.

---

## API-006: Create booking

Status: READY_FOR_INTEGRATION (2026-12-11)

Feature: Booking review and confirm.
Purpose: Create a booking where Django prices the stay, verifies availability, and creates the guest in the same transaction.

Method: POST

Endpoint: `/api/bookings/`

Authentication: None. Rate limited to 30 requests/minute.

Request body:
```json
{
  "guest": {"full_name": "string, max 150", "email": "string", "phone": "string, max 30, optional"},
  "room_type": 2,
  "rate_plan": 1,
  "check_in": "2027-01-10",
  "check_out": "2027-01-13",
  "adults": 2,
  "children": 0,
  "rooms_count": 1,
  "special_requests": "optional, max 1000"
}
```
`children` defaults to 0, `rooms_count` to 1. Price and status fields are ignored if sent.

Response 201:
`{booking_reference, status: "confirmed", guest: {full_name, email, phone}, room_type, room_type_name, rate_plan, rate_plan_name, check_in, check_out, adults, children, rooms_count, nightly_rate, total_nights, total_price, currency, cancellation_type, cancellation_terms, special_requests}`

Validation: same date and occupancy limits as API-004; the rate plan must be active and priced for the room type.

Error handling:
- 400 `{field: [messages]}`; guest errors are nested: `{"guest": {"email": [...]}}`.
- 409 `{"detail": "...", "code": "not_available"}` when the rooms are gone. Send the user back to search.
- 429 when rate limited.
- There is no idempotency key: do not retry automatically after a timeout, and disable the Confirm button while submitting.

Frontend usage: Not integrated yet (`review-step.tsx`, `ConfirmedBooking` in `types/booking.ts`).

Backend verification:
- `bookings/serializers.py` (`BookingCreateSerializer`). Success, 409 and validation covered by tests; empty-body 400 checked with curl.

---

## API-007: Booking lookup by reference

Status: READY_FOR_INTEGRATION (2026-12-11)

Feature: Booking confirmation page and "find my booking".

Method: POST

Endpoint: `/api/bookings/lookup/`

Authentication: Booking reference plus guest email. Rate limited to 30 requests/minute.

Request body: `{"booking_reference": "uuid", "email": "string"}` (email is case-insensitive).

Response 200: same shape as the API-006 201 response. `status` may be any of `pending`, `confirmed`, `cancelled`, `checked_in`, `checked_out`, `expired`.

Error handling: 404 `{"detail": "Booking not found."}` for any mismatch, including a malformed reference. 400 for missing fields or an invalid email. 429 when rate limited.

Frontend usage: Not integrated yet (`booking-confirmation.tsx`).

Backend verification:
- Tests in `bookings/tests.py`; 404 checked with curl.

---

## API-008: Frontend access to Django (CORS and server-to-server)

Status: PENDING (informational; no blocker)

Frontend usage: All Django calls are made server-side from Next.js (`lib/api/django.ts`, `DJANGO_API_URL`). The browser never calls Django, so CORS is not needed.

Notes:
- Every Next.js to Django request has an 8 second timeout and is not retried.
- When integrating booking APIs, proxy them through Next.js route handlers (whitelisted fields only).
- Rate limits are keyed by client IP. All traffic arrives from the Next.js server, so the limits apply to the **whole site**. Revisit before real traffic (forward the visitor IP from a trusted proxy, or add a service token). Counters are per Django process.
- Still open: restrict `ALLOWED_HOSTS`, move `SECRET_KEY` and `DEBUG` to the environment.

---

## API-009: Unauthenticated CRUD on guests and bookings

Status: READY_FOR_INTEGRATION (fixed 2026-12-11; no frontend work needed)

All `/api/guests/` routes, and list, retrieve, update and delete on `/api/bookings/`, now require a Django staff user (403 otherwise). The only public booking operations are create (API-006) and lookup (API-007).

Backend verification:
- Permission tests in `bookings/tests.py`; anonymous 403 checked with curl.

---

## API-010: Site content

Status: READY_FOR_INTEGRATION (2026-12-11)

Feature: Hotel details, contact, page text, facilities, policies and photos.
Purpose: Replace the static content in `content/site.ts` and the hardcoded page text. Editable in Django admin.

Method: GET

Endpoint: `/api/content/`

Authentication: None.

Response 200 (not paginated):
```
{
  hotel: {name, short_name, tagline, type, category, location, address,
          short_description, long_description: string[], languages: string[], target_guests: string[],
          phone, email, website, reception_hours, enquiry_hours, instagram, facebook,
          sample_notice, policies_notice, total_rooms: number} | null,
  pages: {[slug]: {slug, title, description, body: string[], notice}},
  facilities: [{title, description, icon, group}],
  policies: [{title, items: string[]}],
  photos: [{placement: "hero"|"about"|"facilities"|"gallery", image: string, alt, caption}]
}
```
Page slugs: `home`, `about`, `rooms`, `facilities`, `gallery`, `contact`. Lists are already in display order.

Frontend usage: Not integrated. `tel:` links and navigation stay in the frontend. Image URLs point at Django, so `next.config.ts` must allow that host for `next/image`.

Backend verification:
- `content/` app; tests in `content/tests.py`; response and an image URL checked with curl.

Notes:
- Address, phone, email, website, hours, policies and photos are placeholder or sample values.
- Media files are served by Django only when `DEBUG` is on; production needs a media server.

---

## API-011: Chatbot

Status: READY_FOR_INTEGRATION (backend verified against live Gemini, 2026-12-23)

Feature: Chat widget on the site.
Purpose: Let guests ask about the hotel, check availability and rates, and book, look up or cancel a booking in conversation. Django owns the conversation, the hotel knowledge and all prices; the frontend only shows messages.

Method: POST

Endpoint: `/api/chat/`

Authentication: None. Rate limited to 20 requests/minute.

Request body: `{"message": "string, 1-1000 chars", "session_id": "uuid, optional"}`

Response 200:
`{session_id: uuid, reply: string, booking: Booking | null}`
`booking` is the same object as the API-006 201 response: `{booking_reference, status, guest: {full_name, email, phone}, room_type, room_type_name, rate_plan, rate_plan_name, check_in, check_out, adults, children, rooms_count, nightly_rate, total_nights, total_price, currency, cancellation_type, cancellation_terms, special_requests}`.

When `booking` is set: a booking was confirmed, looked up or cancelled during this message. Check `status` to tell which: `confirmed` for a new booking, `cancelled` after a cancellation, and the booking's current status for a lookup. It is `null` for every other message, including while a booking is only being prepared.

Session handling: Store `session_id` (for example in localStorage) and send it with every message. A missing or unknown id starts a new conversation. The server uses the last 10 messages as context.

Errors:
- 400 `{field: [messages]}` (DRF validation, e.g. empty or over-long `message`, invalid `session_id`).
- 429 when rate limited (20/min).
- 503 `{"detail": "..."}`: the assistant is busy (free Gemini quota or timeout). Show `detail` and let the user retry. A not-configured API key also returns 503, with the "unavailable" text.
- 502 `{"detail": "..."}`: the assistant is unavailable. Show `detail`.
- A failed first message does not create a session; keep the same id for retries once you have one.

Latency: Replies typically take 3-15 s (the model may call several tools). Show a typing indicator and use a request timeout of at least 60 s, which is more than the 8 s default in API-008. Do not retry automatically; a retry could repeat a booking step.

Restore a conversation: `GET /api/chat/{session_id}/` returns `{session_id, messages: [{role: "user" | "model", text, created_at}]}` in order. 404 `{"detail": "..."}` if the id is unknown. No authentication; the session id is the only secret, so treat it as private.

Reply format: Plain text with line breaks and simple `- ` lists; render newlines. The model may occasionally use `**bold**`; use a minimal markdown renderer or strip it. No headings or HTML.

Booking flow as the user sees it:
1. Guest gives dates and adults; the bot shows options and prices (from Django, in PKR).
2. Guest picks a room type and rate plan and gives full name and email (phone optional).
3. The bot shows a summary and asks to confirm. It books only after the guest says yes in a later message (the pending summary expires after 15 minutes).
4. The reply gives the booking reference, and `booking` is set; a booking card can be shown from it. The reference is `booking.booking_reference`. Payment is at the hotel.
5. Lookup and cancellation need the reference and the booking email, and cancellation also asks for confirmation first.

Frontend usage: Not integrated yet. Proxy through a Next.js route handler (see API-008), whitelisting `message` and `session_id`.

Backend verification:
- `llms/views.py`, `llms/chat.py`, `llms/tools.py`, `llms/serializers.py`. Run against live Gemini on 2026-12-23. Models are tried in order (`GEMINI_CHAT_MODELS`) when one is busy; each Gemini call has a 20 s timeout.

Notes:
- Throttling is keyed by client IP and all traffic arrives from the Next.js server, so the 20/min limit applies to the **whole site** (see API-008). Revisit before real traffic.
- Chat history and bookings made through chat are stored in Django. Retention of chat history: TO BE CONFIRMED.
- The bot answers in English or Urdu (including Roman Urdu) and declines unrelated topics. Hotel content it relies on (address, phone, policies) is placeholder data, see API-010.
- Gemini free-tier quota is shared by the whole site; paid quota: TO BE CONFIRMED.

---

## Integration Summary

| API ID | Feature | Status |
|---|---|---|
| API-001 | Room types list | INTEGRATED (verified) |
| API-002 | Room type detail | INTEGRATED (verified) |
| API-003 | Rooms list (display-only "from" rates) | INTEGRATED (verified) |
| API-004 | Availability search | READY_FOR_INTEGRATION |
| API-005 | Rate plans with pricing | READY_FOR_INTEGRATION |
| API-006 | Booking create | READY_FOR_INTEGRATION |
| API-007 | Booking lookup by reference | READY_FOR_INTEGRATION |
| API-008 | CORS and server-to-server access | PENDING (informational) |
| API-009 | Unauthenticated guest and booking CRUD | READY_FOR_INTEGRATION (fixed) |
| API-010 | Site content | READY_FOR_INTEGRATION |
| API-011 | Chatbot | READY_FOR_INTEGRATION |

## Backend Decisions

- Currency: DECIDED. PKR, stated in price responses.
- Booking status on creation: DECIDED. `confirmed` immediately.
- Customer-facing booking reference format: OPEN. Currently a UUID.
- Source of room size and images: DECIDED. Django (API-001, API-010). Structured amenities: OPEN.
- Standard room bed text ("1 Double Bed" in Django vs "1 Queen Bed" in hotel content): OPEN.
- Cancellation text: Django now returns `cancellation_terms` per rate plan (sample wording, to be confirmed). Payment and other policy text: OPEN.
- Static copy vs Django amenities: OPEN.
- Taxes and fees: OPEN.
