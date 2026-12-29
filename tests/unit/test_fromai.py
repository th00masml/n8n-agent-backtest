import pytest

from n8n_agent_backtest.extract.fromai import FromAiError, schema_from_parameters


def properties(text):
    return schema_from_parameters({"p": text})["properties"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("={{ $fromAI('city') }}", {"city": {"type": "string"}}),
        (
            '={{ $fromAI("city", "City name") }}',
            {"city": {"type": "string", "description": "City name"}},
        ),
        (
            "={{ $fromAI(`city`, `City`, `string`) }}",
            {"city": {"type": "string", "description": "City"}},
        ),
        (
            "={{ $fromAI('n', 'Count', 'number') }}",
            {"n": {"type": "number", "description": "Count"}},
        ),
        ("={{ $fromAI('n', '', 'NUMBER') }}", {"n": {"type": "number"}}),
        (
            "={{ $fromAI('b', 'Flag', 'boolean', false) }}",
            {"b": {"type": "boolean", "description": "Flag", "default": False}},
        ),
        (
            "={{ $fromAI('n', 'Page', 'number', 1.0) }}",
            {"n": {"type": "number", "description": "Page", "default": 1}},
        ),
        (
            "={{ $fromAI('n', 'Page', 'number', '') }}",
            {"n": {"type": "number", "description": "Page"}},
        ),
        (
            "={{ $fromAI('s', 'Note', 'string', 'none') }}",
            {"s": {"type": "string", "description": "Note", "default": "none"}},
        ),
        ("={{ $fromAI('j', 'Filter', 'json') }}", {"j": {"description": "Filter"}}),
        (
            "={{ $fromAI('j', 'Filter', 'json', '{\"a\": 1}') }}",
            {"j": {"description": "Filter", "default": {"a": 1}}},
        ),
        (
            "={{ $fromAI('c', 'Commas, (brackets) and \\'quotes\\'') }}",
            {"c": {"type": "string", "description": "Commas, (brackets) and 'quotes'"}},
        ),
        (
            "={{ /*n8n-auto-generated-fromAI-override*/ $fromAI('To', ``, 'string') }}",
            {"To": {"type": "string"}},
        ),
        (
            "=a {{ $fromAI('x') }} b {{ $fromAI( 'y' , 'Why' ) }}",
            {"x": {"type": "string"}, "y": {"type": "string", "description": "Why"}},
        ),
        ("={{ $fromAI('x').toUpperCase() + fn($json.a) }}", {"x": {"type": "string"}}),
        ("={{ $FROMAI ('x') }}", {"x": {"type": "string"}}),
        ("no call here", {}),
    ],
)
def test_properties(text, expected):
    assert properties(text) == expected


def test_nested_parameters_and_required_list():
    parameters = {
        "url": "={{ $fromAI('path') }}",
        "query": {
            "parameters": [{"value": "={{ $fromAI('page', '', 'number', 2) }}"}, {"value": 3}]
        },
        "again": "={{ $fromAI('path') }}",
    }
    assert schema_from_parameters(parameters) == {
        "type": "object",
        "properties": {"path": {"type": "string"}, "page": {"type": "number", "default": 2}},
        "required": ["path"],
        "additionalProperties": False,
        "$schema": "http://json-schema.org/draft-07/schema#",
    }


def test_no_required_key_if_everything_has_a_default():
    assert "required" not in schema_from_parameters({"p": "={{ $fromAI('a', '', 'string', 'x') }}"})


@pytest.mark.parametrize(
    "text",
    [
        "={{ $fromAI('a', 'b' }}",
        "={{ $fromAI('a', '', 'date') }}",
        "={{ $fromAI() }}",
        "={{ $fromAI('a b') }}",
    ],
)
def test_calls_n8n_rejects(text):
    with pytest.raises(FromAiError):
        properties(text)
