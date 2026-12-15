"""Large source notes must remain practical to search with small snippet budgets."""
from backend.services.retrieval_service import find_matches


def test_repeated_matches_keep_dense_evidence_and_exact_offsets():
    content = ('impeller ' * 20000) + '\n# Evidence\nimpeller seal replacement interval.\n'
    [match] = find_matches(content, 'impeller seal', snippet_length=250, max_snippets=1)
    assert 'impeller seal' in match['text']
    assert match['text'] == content[match['start_char']:match['end_char']]
    assert match['terms'] == ['impeller', 'seal']


def test_a_token_larger_than_the_window_does_not_raise():
    assert find_matches('impeller' + 'x' * 10000, 'impeller', snippet_length=250) == []
