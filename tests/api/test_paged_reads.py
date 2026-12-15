"""Large-vault traversal, policy isolation, and exact resumable source reads."""
import uuid
import random

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import event

from backend.models import db, Node, Version, Vault, VaultAccess, VaultRole


@pytest.fixture()
def reads(app, client, test_vault_1_obj, test_user_1_obj):
    vault_id, user_id = test_vault_1_obj.id, test_user_1_obj.id
    token = create_access_token(identity=str(user_id), additional_claims={'actor_type': 'mcp'})
    human = create_access_token(identity=str(user_id))
    headers = {'Authorization': f'Bearer {token}'}

    def add(title='Duplicate', content='Source: impeller seal. 日本語\n', parent_id=None, policy='allow'):
        node = Node(id=str(uuid.uuid4()), vault_id=vault_id, current_version=1,
                    parent_id=parent_id, ai_read_policy=policy)
        db.session.add(node)
        db.session.flush()
        db.session.add(Version(node_id=node.id, author_id=user_id, version=1, title=title, content=content))
        db.session.flush()
        return node

    base = f'/api/vaults/{vault_id}/nodes'

    def page(path='/', **params):
        response = client.get(base + path, headers=headers,
                              query_string={'format': 'page', **params})
        assert response.status_code == 200, response.text
        assert len(response.data) <= app.config['READ_RESPONSE_MAX_BYTES']
        return response.get_json()

    return {'vault_id': vault_id, 'user_id': user_id, 'headers': headers,
            'human': {'Authorization': f'Bearer {human}'}, 'base': base,
            'add': add, 'page': page}


def test_walk_2400_visible_nodes_one_level_at_a_time_without_loading_content(app, client, reads):
    add = reads['add']
    nodes = []
    # Duplicate titles exercise the ID tie-breaker; long Unicode titles exercise bytes.
    for i in range(2400):
        parent = nodes[-1].id if i % 100 in range(1, 21) else None
        nodes.append(add(('日本語 👩🏽‍💻 ' * 25)[:240] if i % 17 == 0 else 'Duplicate', parent_id=parent))
    hidden = add('Hidden subtree', policy='deny')
    add('Hidden child', parent_id=hidden.id)
    quarantine = add('Quarantine', policy='explicit_only')
    add('Quarantine child', parent_id=quarantine.id)
    db.session.commit()
    sql = []
    def capture(conn, cursor, statement, params, context, executemany):
        sql.append(statement)
    event.listen(db.engine, 'before_cursor_execute', capture)
    visited, queue = [], [None]
    try:
        while queue:
            parent = queue.pop(0)
            cursor = None
            while True:
                result = reads['page'](parent_id=parent or '', limit=50, **({'cursor': cursor} if cursor else {}))
                assert result['returned'] == len(result['items'])
                assert result['items'] or not result['next_cursor']
                for item in result['items']:
                    assert set(item) <= {'id', 'parent_id', 'title', 'has_children', 'title_truncated'}
                    assert len(item['id']) == 36
                    assert item['parent_id'] == parent
                    visited.append(item['id'])
                    if item['has_children']:
                        queue.append(item['id'])
                cursor = result['next_cursor']
                assert result['truncated'] == bool(cursor)
                if cursor is None:
                    break
    finally:
        event.remove(db.engine, 'before_cursor_execute', capture)
    assert len(visited) == len(set(visited)) == 2400
    assert set(visited) == {n.id for n in nodes}
    index_queries = [s for s in sql if 'AS has_children' in s]
    assert index_queries and all('LIMIT' in s for s in index_queries)
    assert all('versions.content' not in s and 'nodes.ai_summary' not in s for s in index_queries)


def test_policy_is_applied_before_paging_and_has_children_does_not_leak(reads):
    a = reads['add']('A', policy='deny')
    reads['add']('A descendant', parent_id=a.id)
    b = reads['add']('B')
    reads['add']('Hidden child', parent_id=b.id, policy='deny')
    q = reads['add']('C', policy='explicit_only')
    reads['add']('Allowed child', parent_id=q.id)
    db.session.commit()
    result = reads['page'](limit=1)
    assert result['items'] == [{'id': b.id, 'parent_id': None, 'title': 'B', 'has_children': False}]
    assert result['next_cursor'] is None
    assert {n['id'] for n in reads['page'](include_quarantined='true')['items']} == {b.id, q.id}


def test_cursors_bind_user_vault_parent_and_quarantine(client, reads, test_user_2_obj):
    for _ in range(4):
        reads['add']()
    db.session.commit()
    cursor = reads['page'](limit=1)['next_cursor']
    assert cursor
    for params in [{'include_quarantined': 'true'}, {'cursor': cursor[:-1] + '!'}]:
        response = client.get(reads['base'] + '/', headers=reads['headers'],
            query_string={'format': 'page', 'cursor': cursor, **params})
        assert response.status_code == 400
    db.session.add(VaultAccess(vault_id=reads['vault_id'], user_id=test_user_2_obj.id, role=VaultRole.VIEWER))
    other_vault = Vault(name='Another', owner_id=reads['user_id'])
    db.session.add(other_vault)
    db.session.commit()
    token = create_access_token(identity=str(test_user_2_obj.id), additional_claims={'actor_type': 'mcp'})
    response = client.get(reads['base'] + '/', headers={'Authorization': f'Bearer {token}'},
                          query_string={'format': 'page', 'cursor': cursor})
    assert response.status_code == 400
    response = client.get(f'/api/vaults/{other_vault.id}/nodes/', headers=reads['headers'],
                          query_string={'format': 'page', 'cursor': cursor})
    assert response.status_code == 400


def test_cursor_rechecks_changed_permissions_and_stale_anchor(client, reads):
    for _ in range(4):
        reads['add']()
    db.session.commit()
    first = reads['page'](limit=1)
    anchor = db.session.get(Node, first['items'][0]['id'])
    anchor.ai_read_policy = 'deny'
    db.session.commit()
    response = client.get(reads['base'] + '/', headers=reads['headers'],
                          query_string={'format': 'page', 'cursor': first['next_cursor']})
    assert response.status_code == 409
    first = reads['page'](limit=1)
    anchor = db.session.get(Node, first['items'][0]['id'])
    db.session.query(Version).filter_by(node_id=anchor.id, version=1).update({'title': 'Changed'})
    db.session.commit()
    response = client.get(reads['base'] + '/', headers=reads['headers'],
                          query_string={'format': 'page', 'cursor': first['next_cursor']})
    assert response.status_code == 409


def test_cursor_expires_and_cannot_move_to_other_parent(app, client, reads):
    parent = reads['add']('Parent')
    for _ in range(3):
        reads['add'](parent_id=parent.id)
        reads['add']()
    db.session.commit()
    cursor = reads['page'](limit=1)['next_cursor']
    response = client.get(reads['base'] + '/', headers=reads['headers'], query_string={
        'format': 'page', 'cursor': cursor, 'parent_id': parent.id})
    assert response.status_code == 400
    previous = app.config['READ_CURSOR_MAX_AGE']
    app.config['READ_CURSOR_MAX_AGE'] = -1
    try:
        response = client.get(reads['base'] + '/', headers=reads['headers'],
                              query_string={'format': 'page', 'cursor': cursor})
        assert response.status_code == 400
    finally:
        app.config['READ_CURSOR_MAX_AGE'] = previous


def test_passages_reconstruct_oversized_unicode_note_and_detect_version_change(client, reads):
    content = ('Exact source. 日本語 👩🏽‍💻 \"\\\n' * 1200)
    node = reads['add']('Long note', content)
    db.session.commit()
    offset, pieces = 0, []
    while True:
        result = reads['page']('/' + node.id, format='passage', offset=offset, version=1, length=20000)
        assert result['content'] == content[result['start_char']:result['end_char']]
        pieces.append(result['content'])
        if result['next_offset'] is None:
            break
        assert result['next_offset'] > offset
        offset = result['next_offset']
    assert ''.join(pieces) == content
    db.session.add(Version(node_id=node.id, author_id=reads['user_id'], version=2, title='New', content='Updated'))
    node.current_version = 2
    db.session.commit()
    response = client.get(reads['base'] + '/' + node.id, headers=reads['headers'],
                          query_string={'format': 'passage', 'offset': 20, 'version': 1})
    assert response.status_code == 409
    historical = reads['page']('/' + node.id, format='passage', offset=20, version=1, historical='true')
    assert historical['historical'] is True
    assert historical['content'] == content[20:historical['end_char']]


@pytest.mark.parametrize('params', [{'offset': -1}, {'length': 0}, {'offset': 1}, {'version': 0}, {'offset': 'bad'}])
def test_invalid_passages_return_400_or_version_conflict(client, reads, params):
    node = reads['add']()
    db.session.commit()
    response = client.get(reads['base'] + '/' + node.id, headers=reads['headers'],
                          query_string={'format': 'passage', **params})
    assert response.status_code in (400, 409)


def test_search_pages_and_passages_return_the_exact_source(client, reads):
    sources = {}
    for i in range(10):
        content = 'Prelude. ' * 50 + 'impeller seal evidence 日本語 ' + ('appendix. ' * 100)
        node = reads['add']('Duplicate evidence', content)
        sources[node.id] = content
    reads['add']('Hidden', 'impeller seal', policy='deny')
    db.session.commit()
    cursor, found = None, []
    while True:
        result = reads['page']('/full-search', q='impeller', **({'cursor': cursor} if cursor else {}))
        assert len(result['results']) <= 3
        for hit in result['results']:
            assert 'ai_summary' not in hit and 'content' not in hit
            assert len(hit['matches']) == 1
            match = hit['matches'][0]
            assert match['text'] == sources[hit['id']][match['start_char']:match['end_char']]
            passage = reads['page']('/' + hit['id'], format='passage', offset=match['start_char'],
                                    length=len(match['text']), version=hit['version'])
            assert passage['content'] == match['text']
            found.append(hit['id'])
        cursor = result['next_cursor']
        if not cursor:
            break
    assert len(found) == len(set(found)) == 10


def test_search_cursor_rejects_different_query_and_supports_subtrees(client, reads):
    root = reads['add']('Root')
    for _ in range(4):
        reads['add'](parent_id=root.id)
    outside = reads['add']('Outside')
    db.session.commit()
    first = reads['page']('/full-search', q='impeller', limit=1, subtree_root_id=root.id)
    assert first['results'][0]['id'] != outside.id
    response = client.get(reads['base'] + '/full-search', headers=reads['headers'], query_string={
        'format': 'page', 'q': 'seal', 'limit': 1, 'subtree_root_id': root.id, 'cursor': first['next_cursor']})
    assert response.status_code == 400


def test_oversized_search_first_hit_still_progresses_to_next_id(reads):
    for _ in range(4):
        reads['add']('Unicode ' * 30, 'impeller ' + '日本語' * 10000)
    db.session.commit()
    seen, cursor = [], None
    while True:
        page = reads['page']('/full-search', q='impeller', snippet_length=4000,
                             max_snippets=10, max_bytes=2048,
                             **({'cursor': cursor} if cursor else {}))
        assert page['results']
        seen.extend(hit['id'] for hit in page['results'])
        cursor = page['next_cursor']
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 4


def test_small_budget_title_lookup_and_bulk_are_resumable(client, reads, app):
    nodes = [reads['add']('CLAUDE.md' if i == 0 else 'Note', '日本語 \"\\\n' * 1000) for i in range(8)]
    db.session.commit()
    result = reads['page'](title='CLAUDE.md', max_bytes=2048)
    assert len(result) == 1 and result[0]['next_offset'] > 0
    ids, seen, cursor = [n.id for n in nodes], [], None
    while True:
        response = client.post(reads['base'] + '/bulk-get?format=page', headers=reads['headers'],
                               json={'node_ids': ids, 'cursor': cursor})
        assert response.status_code == 200, response.text
        assert len(response.data) <= 5120
        page = response.get_json()
        assert page['items']
        seen.extend(n['id'] for n in page['items'])
        cursor = page['next_cursor']
        if not cursor:
            break
    assert seen == ids
    response = client.post(reads['base'] + '/bulk-get?format=page', headers=reads['headers'],
                           json={'node_ids': ids * 3})
    assert response.status_code == 400


def test_legacy_human_tree_and_full_note_are_unchanged(client, reads):
    root = reads['add']('Root', 'Complete source')
    child = reads['add']('Child', parent_id=root.id)
    db.session.commit()
    tree = client.get(reads['base'] + '/', headers=reads['human']).get_json()
    assert tree[0]['children'][0]['id'] == child.id
    note = client.get(reads['base'] + '/' + root.id, headers=reads['human']).get_json()
    assert note['content'] == 'Complete source'


def test_version_history_pages_metadata_and_historical_passages(client, reads):
    node = reads['add']('Versioned', 'old 日本語 ' * 2000)
    db.session.flush()
    old_id = db.session.execute(db.select(Version.id).filter_by(node_id=node.id, version=1)).scalar_one()
    for version in range(2, 35):
        db.session.add(Version(node_id=node.id, author_id=reads['user_id'], version=version,
                               title='Versioned', content='new source ' * 2000))
    node.current_version = 34
    db.session.commit()
    seen, cursor = [], None
    while True:
        page = reads['page']('/' + node.id + '/versions', limit=10,
                             **({'cursor': cursor} if cursor else {}))
        assert all('content' not in row for row in page['items'])
        seen.extend(row['version'] for row in page['items'])
        cursor = page['next_cursor']
        if not cursor:
            break
    assert seen == list(range(34, 0, -1))
    passage = reads['page']('/' + node.id + '/versions/' + str(old_id), format='passage', length=20000)
    assert passage['version'] == 1 and passage['historical'] is True
    assert passage['content'] == ('old 日本語 ' * 2000)[:passage['end_char']]
    node.ai_read_policy = 'deny'
    db.session.commit()
    response = client.get(reads['base'] + '/' + node.id + '/versions/' + str(old_id),
                          headers=reads['headers'], query_string={'format': 'passage'})
    assert response.status_code == 403


@pytest.mark.parametrize('path', ['context', 'context-search'])
def test_bundle_byte_budget_includes_large_metadata_and_retains_source_id(client, reads, path):
    root = reads['add']('Hub', 'impeller ' + '日本語' * 2000)
    root.ai_summary = 'large summary ' * 2000
    root.tags = ['large tag' * 200] * 100
    reads['add']('Child', 'impeller ' + '日本語' * 1000, parent_id=root.id)
    db.session.commit()
    endpoint = '/' + root.id + '/context' if path == 'context' else '/context-search'
    response = client.get(reads['base'] + endpoint, headers=reads['headers'], query_string={
        'q': 'impeller', 'max_bytes': 2048, 'include_content': 'full',
        'include_summaries': 'true', 'max_chars': 30000})
    assert response.status_code == 200, response.text
    assert len(response.data) <= 2048
    bundle = response.get_json()
    assert bundle['truncated'] is True
    if path == 'context':
        assert bundle['root']['id'] == root.id
    else:
        assert bundle['items'] and bundle['items'][0]['id']


def test_passage_query_fetches_substring_instead_of_entire_note(reads):
    node = reads['add']('Huge', '本文' * 50000)
    db.session.commit()
    statements = []
    def capture(conn, cursor, statement, params, context, executemany):
        statements.append(statement)
    event.listen(db.engine, 'before_cursor_execute', capture)
    try:
        passage = reads['page']('/' + node.id, format='passage', length=20)
        assert len(passage['content']) == 20
    finally:
        event.remove(db.engine, 'before_cursor_execute', capture)
    content_queries = [s for s in statements if 'versions.content' in s]
    assert len(content_queries) == 1
    assert 'substr(versions.content,' in content_queries[0]
    assert 'length(coalesce(versions.content,' in content_queries[0]


def test_bulk_quarantine_opt_in_requires_a_json_boolean(client, reads):
    node = reads['add']('Quarantine', policy='explicit_only')
    db.session.commit()
    response = client.post(reads['base'] + '/bulk-get?format=page', headers=reads['headers'],
                           json={'node_ids': [node.id], 'include_quarantined': 'false'})
    assert response.status_code == 400
    assert 'content' not in response.get_json()


@pytest.mark.parametrize('body', [None, [], 'invalid'])
def test_paged_bulk_requires_a_json_object(client, reads, body):
    response = client.post(reads['base'] + '/bulk-get?format=page', headers=reads['headers'], json=body)
    assert response.status_code == 400


def test_smallest_index_budget_preserves_parent_and_child_fields(client, reads):
    # Control characters expand when serialized, even when the UTF-8 title is small.
    generator = random.Random(37)
    title = ''.join(generator.choice([chr(i) for i in range(1, 32)]) for _ in range(255))
    roots = [reads['add'](title) for _ in range(3)]
    for root in roots:
        reads['add']('Child', parent_id=root.id)
    db.session.commit()
    response = client.get(reads['base'] + '/', headers=reads['headers'], query_string={
        'format': 'page', 'limit': 50, 'max_bytes': 2048})
    assert response.status_code == 200
    assert len(response.data) <= 2048
    page = response.get_json()
    assert page['items'] and page['next_cursor']
    for item in page['items']:
        assert item['parent_id'] is None
        assert item['has_children'] is True
        assert len(item['id']) == 36
        assert item['title_truncated'] is True
