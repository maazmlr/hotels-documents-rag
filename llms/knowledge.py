import hashlib

from django.conf import settings
from django.db import transaction

from content.models import Faq, Facility, HotelInfo, PageText, Policy, lines
from rooms.models import RatePlan, RoomType

from . import gemini

MIN_SCORE = 0.6


def _block(heading, *parts):
    return '\n'.join([heading, *[p for p in parts if p]])


def _field(label, value):
    return f'{label}: {value}' if value else ''


def _hotel_chunks(hotel):
    overview = _block(
        f'About {hotel.name}',
        _field('Type', hotel.type),
        _field('Category', hotel.category),
        _field('Location', hotel.location),
        _field('Address', hotel.address),
        hotel.short_description,
        hotel.long_description,
        _field('Languages spoken', ', '.join(lines(hotel.languages))),
        _field('Ideal for', ', '.join(lines(hotel.target_guests))),
    )
    contact = _block(
        f'Contact details for {hotel.name}',
        _field('Phone', hotel.phone),
        _field('Email', hotel.email),
        _field('Website', hotel.website),
        _field('Reception hours', hotel.reception_hours),
        _field('Enquiry hours', hotel.enquiry_hours),
        _field('Instagram', hotel.instagram),
        _field('Facebook', hotel.facebook),
    )
    return {
        'hotel:overview': ('hotel', 'Hotel overview', overview),
        'hotel:contact': ('hotel', 'Contact details', contact),
    }


def _facility_chunk(f):
    text = _block(f'Facility: {f.title}', _field('Category', f.group), f.description)
    return f'facility:{f.pk}', ('facility', f.title, text)


def _policy_chunk(p):
    rules = [f'- {rule}' for rule in lines(p.items)]
    return f'policy:{p.pk}', ('policy', p.title, _block(f'Policy: {p.title}', *rules))


def _faq_chunk(q):
    return f'faq:{q.pk}', ('faq', q.question, f'Q: {q.question}\nA: {q.answer}')


def _page_chunk(page):
    text = _block(f'Page: {page.title}', page.description, page.body)
    return f'page:{page.slug}', ('page', page.title, text)


def _room_type_chunk(r):
    bathroom = 'Private bathroom' if r.has_private_bathroom else 'Shared bathroom'
    text = _block(
        f'Room type: {r}',
        r.description,
        _field('Bed configuration', r.bed_configuration),
        _field('Capacity', f'{r.capacity} guests'),
        _field('Size', f'{r.size_sqft} sq ft' if r.size_sqft else ''),
        bathroom,
        _field('Amenities', ', '.join(lines(r.amenities))),
    )
    return f'room_type:{r.pk}', ('room_type', str(r), text)


def _rate_plan_chunk(rp):
    text = _block(
        f'Rate plan: {rp.name}',
        _field('Board basis', rp.board_basis.replace('_', ' ')),
        _field('Cancellation', rp.get_cancellation_type_display()),
        rp.cancellation_terms,
    )
    return f'rate_plan:{rp.pk}', ('rate_plan', rp.name, text)


def build_chunks():
    """Return {key: (source, title, text)} for all descriptive content. No prices."""
    chunks = {}
    hotel = HotelInfo.objects.first()
    if hotel:
        chunks.update(_hotel_chunks(hotel))
    chunks.update(_facility_chunk(f) for f in Facility.objects.all())
    chunks.update(_policy_chunk(p) for p in Policy.objects.all())
    chunks.update(_faq_chunk(q) for q in Faq.objects.all())
    chunks.update(_page_chunk(p) for p in PageText.objects.all() if p.description or p.body)
    chunks.update(_room_type_chunk(r) for r in RoomType.objects.all())
    chunks.update(_rate_plan_chunk(rp) for rp in RatePlan.objects.filter(is_active=True))
    return chunks


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sync_index():
    from .models import KnowledgeChunk

    wanted = build_chunks()
    stored = {c.key: c for c in KnowledgeChunk.objects.all()}
    model = settings.GEMINI_EMBED_MODEL

    to_embed = [
        key for key, (_, _, text) in wanted.items()
        if key not in stored
        or stored[key].text_hash != _hash(text)
        or stored[key].embedding_model != model
    ]
    vectors = gemini.embed_documents([wanted[k][2] for k in to_embed]) if to_embed else []
    deleted = [k for k in stored if k not in wanted]
    counts = {
        'added': sum(1 for k in to_embed if k not in stored),
        'updated': sum(1 for k in to_embed if k in stored),
        'deleted': len(deleted),
        'unchanged': len(wanted) - len(to_embed),
    }

    with transaction.atomic():
        for key, vector in zip(to_embed, vectors):
            source, title, text = wanted[key]
            KnowledgeChunk.objects.update_or_create(key=key, defaults={
                'source': source,
                'title': title[:200],
                'text': text,
                'text_hash': _hash(text),
                'embedding_model': model,
                'embedding': vector,
            })
        KnowledgeChunk.objects.filter(key__in=deleted).delete()
    return counts


def search(query, k=5, min_score=MIN_SCORE):
    from .models import KnowledgeChunk

    vector = gemini.embed_query(query)
    scored = []
    for chunk in KnowledgeChunk.objects.all():
        score = sum(a * b for a, b in zip(vector, chunk.embedding))
        if score >= min_score:
            scored.append({
                'key': chunk.key,
                'source': chunk.source,
                'title': chunk.title,
                'text': chunk.text,
                'score': score,
            })
    scored.sort(key=lambda r: r['score'], reverse=True)
    return scored[:k]
