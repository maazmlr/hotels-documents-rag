import logging

from google.genai import types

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
