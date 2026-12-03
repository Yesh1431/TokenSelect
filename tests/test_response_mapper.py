from src.connectors.response_mapper import get_int, get_path

DATA = {'choices': [{'message': {'content': 'hi'}}], 'usage': {'prompt_tokens': '12'}}


def test_dotted_and_bracket_paths():
    assert get_path(DATA, 'choices.0.message.content') == 'hi'
    assert get_path(DATA, 'choices[0].message.content') == 'hi'


def test_missing_paths_return_default():
    assert get_path(DATA, 'choices.5.message') is None
    assert get_path(DATA, 'nope.x', default='d') == 'd'
    assert get_path(DATA, 'choices.x') is None
    assert get_path(DATA, '') is None


def test_get_int_coerces():
    assert get_int(DATA, 'usage.prompt_tokens') == 12
    assert get_int(DATA, 'choices.0.message.content') is None
