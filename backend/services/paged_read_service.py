"""Small, policy-filtered reads. Queries page in SQL, before loading source text."""
import hashlib

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadData
from sqlalchemy import select, or_, and_, func, case, cast, Float

from backend.models import db, Node, Version
from backend.services import node_policy_service, retrieval_service
from backend.services.vault_service import _verify_vault_access
from backend.services.read_budget import dumps, size, byte_budget, shorten, fit_passage


class StaleRead(ValueError):
    """The caller must restart this traversal or explicitly choose a version."""


def _signer():
    return URLSafeTimedSerializer(current_app.config['JWT_SECRET_KEY'], salt='nexidion-read-page-v1')


def _scope(kind, vault_id, user_id, actor_type, include_quarantined, **filters):
    return hashlib.sha256(dumps([kind, vault_id, user_id, actor_type,
                                 include_quarantined, filters]).encode()).hexdigest()


def _decode(cursor, scope):
    if not cursor:
        return None
    if not isinstance(cursor, str) or len(cursor) > 4096:
        raise ValueError('Invalid cursor.')
    try:
        data = _signer().loads(cursor, max_age=current_app.config.get('READ_CURSOR_MAX_AGE', 3600))
        if data['scope'] != scope or not isinstance(data['after'], list):
            raise ValueError()
        return data['after']
    except (BadData, KeyError, TypeError, ValueError):
        raise ValueError('Invalid or expired cursor for this user, vault, or filter.') from None


def _cursor(scope, after):
    return _signer().dumps({'scope': scope, 'after': after})


def _visible(vault_id, user_id, actor_type, include_quarantined):
    """Exclude forbidden subtrees in SQL, without loading their nodes or content.

    UNION (distinct) also terminates if a corrupt hierarchy contains a cycle.
    """
    if not node_policy_service.is_ai_actor(user_id, actor_type):
        return None
    policies = ['deny'] if include_quarantined else ['deny', 'explicit_only']
    table = Node.__table__
    blocked = select(table.c.id).where(table.c.vault_id == vault_id,
                                      table.c.ai_read_policy.in_(policies)).cte('blocked_nodes', recursive=True)
    children = table.alias('blocked_child')
    blocked = blocked.union(select(children.c.id).join(blocked, children.c.parent_id == blocked.c.id)
                            .where(children.c.vault_id == vault_id))
    return select(blocked.c.id)


def _query(vault_id, user_id, actor_type, include_quarantined):
    _verify_vault_access(vault_id, user_id)
    blocked = _visible(vault_id, user_id, actor_type, include_quarantined)
    query = select(Node.id, Node.parent_id, Node.current_version, Version.id.label('version_id'),
                   Version.title).join(Version, and_(Version.node_id == Node.id,
                                                     Version.version == Node.current_version))
    query = query.where(Node.vault_id == vault_id)
    if blocked is not None:
        query = query.where(Node.id.not_in(blocked))
    return query, blocked


def _node(vault_id, node_id, user_id, actor_type, include_quarantined):
    query, _ = _query(vault_id, user_id, actor_type, include_quarantined)
    row = db.session.execute(query.where(Node.id == node_id)).first()
    if row is None:
        # Preserve direct-read policy refusals without returning hidden metadata.
        node = db.session.get(Node, node_id)
        if node is None or node.vault_id != vault_id:
            raise LookupError('Node not found.')
        node_policy_service.assert_readable(node, user_id, actor_type=actor_type,
                                            include_quarantined=include_quarantined)
        raise LookupError('Node has no current version.')
    return row


def _limit(limit):
    limit = int(limit)
    if not 1 <= limit <= 50:
        raise ValueError('limit must be between 1 and 50.')
    return limit


def _page(rows, scope, position, describe, limit, budget, key='items'):
    result = {key: [], 'returned': 0, 'truncated': False, 'next_cursor': None}
    for index, row in enumerate(rows[:limit]):
        item = describe(row)
        more = index + 1 < len(rows)
        candidate = {key: result[key] + [item], 'returned': index + 1,
                     'truncated': more, 'next_cursor': _cursor(scope, position(row)) if more else None}
        if size(candidate) > budget:
            if not result[key]:
                if 'has_children' in item or item.get('read_with') == 'get_version':
                    # Index/history metadata must retain its navigation contract.
                    item = {**item, 'title': shorten(row.title, 160)}
                else:
                    # Large first search hit: preserve identity and offer a passage read.
                    item = {'id': row.id, 'title': shorten(row.title, 160),
                            'version': row.current_version, 'truncated': True,
                            'read_with': 'read_node_passage', 'start_char': 0}
                if item['title'] != row.title:
                    item['title_truncated'] = True
                candidate[key] = [item]
                if size(candidate) > budget:
                    raise ValueError('Response budget cannot hold one record and its continuation.')
                return candidate
            result['truncated'] = True
            return result
        result = candidate
    return result


def list_nodes(vault_id, user_id, *, parent_id=None, limit=20, cursor=None,
               actor_type=None, include_quarantined=False, max_bytes=None):
    limit, budget = _limit(limit), byte_budget(max_bytes)
    query, blocked = _query(vault_id, user_id, actor_type, include_quarantined)
    if parent_id is not None:
        _node(vault_id, parent_id, user_id, actor_type, include_quarantined)
    scope = _scope('index', vault_id, user_id, actor_type, include_quarantined, parent_id=parent_id)
    after = _decode(cursor, scope)
    query = query.where(Node.parent_id == parent_id)
    if after:
        if len(after) != 3:
            raise ValueError('Invalid cursor.')
        title, node_id, version_id = after
        anchor = db.session.execute(query.where(Node.id == node_id)).first()
        if not anchor or anchor.title != title or anchor.version_id != version_id:
            raise StaleRead('Index changed or access changed. Restart this page without a cursor.')
        query = query.where(or_(Version.title > title, and_(Version.title == title, Node.id > node_id)))
    child = Node.__table__.alias('visible_child')
    has_children = select(child.c.id).where(child.c.vault_id == vault_id,
                                           child.c.parent_id == Node.id)
    if blocked is not None:
        has_children = has_children.where(child.c.id.not_in(blocked))
    query = query.add_columns(has_children.exists().label('has_children'))
    rows = db.session.execute(query.order_by(Version.title, Node.id).limit(limit + 1)).all()
    def describe(row):
        title = shorten(row.title, 320)
        item = {'id': row.id, 'parent_id': row.parent_id, 'title': title, 'has_children': row.has_children}
        if title != row.title:
            item['title_truncated'] = True
        return item
    return _page(rows, scope, lambda r: [r.title, r.id, r.version_id], describe, limit, budget)


def read_passage(vault_id, node_id, user_id, *, offset=0, length=2000, version=None,
                 actor_type=None, include_quarantined=False, max_bytes=None,
                 historical=False, version_id=None):
    offset, length = int(offset), int(length)
    if offset < 0 or not 1 <= length <= 20000:
        raise ValueError('offset must be nonnegative and length between 1 and 20000.')
    if offset and version is None and version_id is None:
        raise ValueError('Continuation requires the version returned by the first passage.')
    row = _node(vault_id, node_id, user_id, actor_type, include_quarantined)
    selected_version, selected_id, title = row.current_version, row.version_id, row.title
    if historical or version_id is not None:
        wanted = select(Version.id, Version.version, Version.title).where(Version.node_id == node_id)
        wanted = wanted.where(Version.id == int(version_id)) if version_id is not None else wanted.where(Version.version == int(version))
        source_version = db.session.execute(wanted).first()
        if source_version is None:
            raise LookupError('Version not found.')
        selected_id, selected_version, title = source_version
    elif version is not None and int(version) != row.current_version:
        raise StaleRead('Node version changed. Restart at offset 0 to read the new version.')
    # PostgreSQL substr uses characters and one-based offsets, like Python slices + 1.
    source = db.session.execute(select(
        func.substr(Version.content, offset + 1, length),
        func.length(func.coalesce(Version.content, ''))).where(Version.id == selected_id)).one()
    if offset > source[1]:
        raise ValueError('offset exceeds source length.')
    record = {'id': row.id, 'vault_id': vault_id, 'title': shorten(title, 320),
              'version': selected_version, 'start_char': offset,
              'content': source[0] or '', 'content_chars': source[1]}
    if historical or version_id is not None:
        record['historical'] = True
        record['version_id'] = selected_id
    if record['title'] != title:
        record['title_truncated'] = True
    return fit_passage(record, byte_budget(max_bytes))


def find_title(vault_id, user_id, title, *, actor_type=None, include_quarantined=False, max_bytes=None):
    if not title or not title.strip():
        raise ValueError('A title is required.')
    query, _ = _query(vault_id, user_id, actor_type, include_quarantined)
    row = db.session.execute(query.where(Version.title.ilike(f'%{title}%')).order_by(
        case((Version.title.ilike(title), 0), else_=1), Version.title, Node.id).limit(1)).first()
    if row is None:
        return []
    passage = read_passage(vault_id, row.id, user_id, actor_type=actor_type,
                           include_quarantined=include_quarantined, max_bytes=max_bytes)
    return [fit_passage(passage, byte_budget(max_bytes) - 2)]


def bulk_nodes(vault_id, user_id, node_ids, *, cursor=None, actor_type=None,
               include_quarantined=False, max_bytes=None):
    if not isinstance(node_ids, list) or not 1 <= len(node_ids) <= 20 or not all(isinstance(n, str) for n in node_ids):
        raise ValueError('node_ids must contain between 1 and 20 IDs.')
    if len(set(node_ids)) != len(node_ids):
        raise ValueError('node_ids must not contain duplicates.')
    budget = byte_budget(max_bytes)
    # Validate the entire small batch before returning any content.
    rows = [_node(vault_id, n, user_id, actor_type, include_quarantined) for n in node_ids]
    scope = _scope('bulk', vault_id, user_id, actor_type, include_quarantined, node_ids=node_ids)
    after = _decode(cursor, scope)
    start = 0
    if after:
        if len(after) != 1 or type(after[0]) is not int or not 0 <= after[0] < len(rows):
            raise ValueError('Invalid cursor.')
        start = after[0] + 1
    remaining = rows[start:]
    positions = {n: i for i, n in enumerate(node_ids)}
    return _page(remaining, scope, lambda r: [positions[r.id]],
                 lambda r: read_passage(vault_id, r.id, user_id, length=1000, version=r.current_version,
                     actor_type=actor_type, include_quarantined=include_quarantined, max_bytes=max_bytes),
                 20, budget)


def list_versions(vault_id, node_id, user_id, *, limit=20, cursor=None,
                  actor_type=None, include_quarantined=False, max_bytes=None):
    limit, budget = _limit(limit), byte_budget(max_bytes)
    _node(vault_id, node_id, user_id, actor_type, include_quarantined)
    scope = _scope('versions', vault_id, user_id, actor_type, include_quarantined, node_id=node_id)
    query = select(Version.id, Version.version.label('current_version'), Version.title,
                   Version.timestamp).where(Version.node_id == node_id)
    after = _decode(cursor, scope)
    if after:
        if len(after) != 2:
            raise ValueError('Invalid cursor.')
        version, version_id = after
        if db.session.execute(query.where(Version.id == version_id, Version.version == version)).first() is None:
            raise StaleRead('Version history changed. Restart without a cursor.')
        query = query.where(or_(Version.version < version, and_(Version.version == version, Version.id < version_id)))
    rows = db.session.execute(query.order_by(Version.version.desc(), Version.id.desc()).limit(limit + 1)).all()
    def describe(row):
        title = shorten(row.title, 320)
        result = {'id': row.id, 'node_id': node_id, 'version': row.current_version,
                  'title': title, 'timestamp': row.timestamp.isoformat(), 'read_with': 'get_version'}
        if title != row.title:
            result['title_truncated'] = True
        return result
    return _page(rows, scope, lambda r: [r.current_version, r.id], describe, limit, budget)


def search(vault_id, user_id, query, *, limit=3, cursor=None, snippet_length=250,
           max_snippets=1, include_content=False, include_summary=False,
           subtree_root_id=None, content_kind=None, authority=None,
           actor_type=None, include_quarantined=False, max_bytes=None):
    limit, budget = _limit(limit), byte_budget(max_bytes)
    if not query or not query.strip():
        raise ValueError('A search query is required.')
    query = query.strip()
    if not 100 <= int(snippet_length) <= 4000 or not 0 <= int(max_snippets) <= 10:
        raise ValueError('snippet_length must be 100..4000 and max_snippets 0..10.')
    base, blocked = _query(vault_id, user_id, actor_type, include_quarantined)
    if subtree_root_id:
        _node(vault_id, subtree_root_id, user_id, actor_type, include_quarantined)
        tree = select(Node.id).where(Node.id == subtree_root_id, Node.vault_id == vault_id).cte('search_subtree', recursive=True)
        child = Node.__table__.alias('search_child')
        tree = tree.union(select(child.c.id).join(tree, child.c.parent_id == tree.c.id)
                          .where(child.c.vault_id == vault_id))
        base = base.where(Node.id.in_(select(tree.c.id)))
    en, de = func.plainto_tsquery('english', query), func.plainto_tsquery('german', query)
    combined_en, combined_de = Version.fts_en.op('||')(Node.fts_summary_en), Version.fts_de.op('||')(Node.fts_summary_de)
    bonus = case((func.lower(Version.title) == query.lower(), 1.0),
                 (Version.title.ilike(f'%{query}%'), cast(func.length(query), Float) / func.nullif(func.length(Version.title), 0)), else_=0.0)
    rank = (func.ts_rank(combined_en, en) + func.ts_rank(combined_de, de) + bonus).label('rank')
    base = base.where(or_(Version.title.ilike(f'%{query}%'), combined_en.op('@@')(en), combined_de.op('@@')(de)))
    if content_kind:
        base = base.where(Node.content_kind == content_kind)
    if authority:
        base = base.where(Node.authority == authority)
    scope = _scope('search', vault_id, user_id, actor_type, include_quarantined, query=query,
                   subtree_root_id=subtree_root_id, content_kind=content_kind, authority=authority,
                   snippet_length=snippet_length, max_snippets=max_snippets,
                   include_content=include_content, include_summary=include_summary)
    base = base.add_columns(rank)
    after = _decode(cursor, scope)
    if after:
        if len(after) != 3:
            raise ValueError('Invalid cursor.')
        score, node_id, version_id = after
        anchor = db.session.execute(base.where(Node.id == node_id)).first()
        if not anchor or anchor.version_id != version_id or anchor.rank != score:
            raise StaleRead('Search changed or access changed. Restart without a cursor.')
        base = base.where(or_(rank < score, and_(rank == score, Node.id > node_id)))
    # Only IDs/ranks for limit+1 matches; load text for returned candidates, never the vault.
    rows = db.session.execute(base.order_by(rank.desc(), Node.id).limit(limit + 1)).all()
    def describe(row):
        node = db.session.get(Node, row.id)
        item = {'id': row.id, 'title': shorten(row.title, 320), 'version': row.current_version,
                'parent_id': row.parent_id, 'relevance_score': row.rank}
        if item['title'] != row.title:
            item['title_truncated'] = True
        item = retrieval_service.enrich_search_result(item, node, query, snippet_length=snippet_length,
                max_snippets=max_snippets, include_content=False, include_summary=False)
        # Full source is still bounded and explicitly marked; passages provide the rest.
        if include_content:
            passage = read_passage(vault_id, row.id, user_id, length=1000, version=row.current_version,
                                  actor_type=actor_type, include_quarantined=include_quarantined, max_bytes=max_bytes)
            item.update({k: passage[k] for k in ('content', 'start_char', 'end_char', 'next_offset', 'truncated')})
        if include_summary:
            summary = node.ai_summary or ''
            item['ai_summary'] = shorten(summary, 500)
            item['summary_truncated'] = item['ai_summary'] != summary
        return item
    return _page(rows, scope, lambda r: [r.rank, r.id, r.version_id], describe, limit, budget, key='results')
