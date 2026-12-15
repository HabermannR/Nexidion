"""Wire-size limits for resumable reads (never used for mutations)."""
import json

from flask import current_app


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def size(value):
    return len(dumps(value).encode('utf-8'))


def byte_budget(requested=None):
    configured = int(current_app.config.get('READ_RESPONSE_MAX_BYTES', 5120))
    if not 2048 <= configured <= 65536:
        raise ValueError('READ_RESPONSE_MAX_BYTES must be between 2048 and 65536.')
    if requested is None:
        return configured
    requested = int(requested)
    if requested < 2048:
        raise ValueError('max_bytes must be at least 2048.')
    return min(requested, configured)


def shorten(text, max_bytes):
    """Return a Unicode prefix; IDs and JSON documents must never pass through here."""
    return text.encode('utf-8')[:max(0, max_bytes)].decode('utf-8', errors='ignore')


def fit_passage(record, budget):
    """Fit exact source text, with offsets measured in Python Unicode characters."""
    text = record['content']
    lo, hi = 0, len(text)
    def candidate(length):
        result = {**record, 'content': text[:length], 'end_char': record['start_char'] + length}
        result['next_offset'] = result['end_char'] if result['end_char'] < result['content_chars'] else None
        result['truncated'] = result['next_offset'] is not None
        return result
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if size(candidate(mid)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    result = candidate(lo)
    if size(result) > budget or (text and not lo):
        raise ValueError('Response budget cannot hold passage metadata and source text.')
    return result


def fit_bundle(bundle, requested=None):
    """Bound bundle metadata as well as text before it crosses the API boundary."""
    budget = byte_budget(requested)
    if size(bundle) <= budget:
        return bundle
    bundle['truncated'] = True
    bundle['hint'] = 'Partial bundle. Use read_node_passage for source text and narrower bundles for neighbours.'
    def compact_item(item, text_bytes=400):
        result = {k: item[k] for k in ('id', 'parent_id', 'version', 'relation', 'distance',
                                      'relation_from', 'content_chars') if k in item}
        result.update(title=shorten(item.get('title') or '', 320), metadata_truncated=True)
        if 'content' in item:
            text = shorten(item['content'], text_bytes)
            result.update(content=text, start_char=0, end_char=len(text),
                          next_offset=len(text) if len(text) < item.get('content_chars', len(item['content'])) else None,
                          content_truncated=len(text) < item.get('content_chars', len(item['content'])))
        return result
    while len(bundle.get('items', [])) > 1 and size(bundle) > budget:
        bundle['items'].pop()
        bundle['omitted_count'] = bundle.get('omitted_count', 0) + 1
    if bundle.get('items') and size(bundle) > budget:
        bundle['items'][0] = compact_item(bundle['items'][0])
    if bundle.get('root') and bundle.get('items') and size(bundle) > budget:
        bundle['items'].pop()
        bundle['omitted_count'] = bundle.get('omitted_count', 0) + 1
    root = bundle.get('root')
    if size(bundle) > budget and root:
        # Drop large asset/tag/link metadata before shortening exact source text.
        source = root.get('content', '')
        compact = {k: root[k] for k in ('id', 'parent_id', 'version', 'content_chars') if k in root}
        compact.update(title=shorten(root.get('title') or '', 320),
                       content=source, start_char=0, metadata_truncated=True)
        compact.setdefault('content_chars', len(source))
        bundle['root'] = {}
        available = budget - size(bundle)
        bundle['root'] = fit_passage(compact, available)
        bundle['content_budget_exhausted'] = True
    if size(bundle) > budget:
        raise ValueError('Response budget cannot hold bundle metadata.')
    return bundle
