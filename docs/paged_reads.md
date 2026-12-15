# Compact, resumable read API

Explicit read formats keep model-facing responses small without changing the
human UI's existing tree, list, and full-note representations. No migration is
needed. MCP clients must migrate to the envelopes below in a coordinated release;
deploy the app API before the corresponding MCP release.

## Browsing

`GET /api/vaults/{vault_id}/nodes/?format=page&limit=20`

Omit `parent_id` for roots; set it to a node UUID to fetch only direct children.
`limit` is 1–50. The response is:

```json
{"items":[{"id":"11111111-2222-4333-8444-555555555555","parent_id":null,"title":"Example","has_children":true}],"returned":1,"truncated":false,"next_cursor":null}
```

No note text, summaries, access records, or descendants are returned. Long titles
are Unicode-safe previews marked `title_truncated`. IDs are always complete.
Ordering is by current title, then ID. Access and inherited AI/quarantine policies
are applied in SQL before paging; `has_children` only reports visible children.
The query selects scalar metadata and fetches at most `limit+1` rows for lookahead.

Pass a non-null `next_cursor` back as `cursor`, keeping the vault, parent, and
quarantine filter unchanged. The cursor is signed, expires after one hour, and is
bound to the user/actor and filters. Access is checked on every request. An edited,
deleted, or newly inaccessible anchor causes HTTP 409: restart that traversal.
Invalid, expired, or cross-scope cursors return HTTP 400. Concurrent mutations are
not a snapshot; complete traversal guarantees apply to a stable vault.

REST `format=tree`, `format=agent_tree`, and `format=list` retain their existing
shapes. MCP maps its own legacy tree/list options to **format=page**, so they cannot
accidentally request the complete vault.

`GET .../nodes/?format=page&title=CLAUDE.md` finds one near-exact title and returns
an array containing a bounded first passage (or an empty array). Continue long
working instructions with the returned offsets and version before proceeding.

## Search

`GET .../nodes/full-search?format=page&q=impeller`

Defaults: `limit=3`, `max_snippets=1`, `snippet_length=250`,
`include_content=false`, `include_summary=false`. Other filters:
`subtree_root_id`, `content_kind`, `authority`, `include_quarantined`.

Returns `results`, `returned`, `truncated`, `next_cursor`. Each hit contains an ID,
title, version, rank, match sources, and verbatim `matches` with character offsets
and versions. Summaries are navigation aids, not evidence; `summary_only=true`
requires reading source before relying on the hit. Ordering is rank descending,
then ID. SQL filters access and subtree before fetching at most `limit+1` hits.

Resume with `cursor` and the same query, excerpt options, and filters. Large hits
may be replaced with an identity preview and `read_with=read_node_passage`; the
cursor advances past the last **returned** ID, never a discarded candidate.
Content and summary opt-ins remain bounded previews, with explicit truncation.

## Source passages

`GET .../nodes/{node_id}?format=passage&offset=0&length=2000`

Returns `id`, `vault_id`, `title`, `version`, `content`, `start_char`, `end_char`,
`content_chars`, `truncated`, `next_offset`. `content` is an exact Unicode source
slice; offsets count code points, not bytes or JavaScript UTF-16 code units.
The database fetches `substr(content, offset+1, length)` and the source length,
rather than materializing an entire large note. `length` is 1–20000, and the final
byte budget can shorten the passage further. Nonempty reads always advance.

For continuation, supply the returned `version` with `offset=next_offset`.
An offset after zero requires a version. If the current version changed, HTTP 409
requires restarting at offset zero. EOF has `next_offset=null`. An offset beyond
EOF returns HTTP 400; exactly EOF returns an empty final passage.

For a historical version number, add `historical=true&version=N`; for its database
ID, use `GET .../nodes/{node_id}/versions/{version_id}?format=passage` with the same
offset/length options. Historical versions still require current node access.

## Version history, batches, and bundles

`GET .../nodes/{node_id}/versions?format=page&limit=20` pages version metadata
newest first. Pass `next_cursor` back as `cursor`; note bodies are excluded.

`POST .../nodes/bulk-get?format=page` accepts JSON `node_ids` (1–20 distinct IDs),
optional `cursor`, and `include_quarantined`. The entire batch is checked for
access before returning any content. `items` contain bounded first passages in
request order; `next_cursor` resumes the batch, while each item's `next_offset`
continues that individual source.

Existing context endpoints accept `max_bytes` to bound the complete serialized
bundle, including metadata. They keep `truncated` and `omitted_count`, retain
source IDs, and provide passage previews when necessary. Use smaller neighbourhoods
to investigate omitted edges; bundles do not provide a complete graph cursor.

## Byte budget and client responsibilities

Set `NEXIDION_READ_MAX_BYTES` (default 5120, range 2048–65536). `max_bytes` can request
a smaller value (minimum 2048), but cannot exceed the configured cap. Explicit
compact reads use compact UTF-8 JSON, counting metadata, escaping, and continuation
fields. Pages stop at complete records; passages stop at Unicode boundaries. The
same value on MCP sets its final serialized text cap. Keep it below client guards.

Write paths and approvals are unaffected. A client must independently budget the
**complete prompt in tokens** and reserve generation space. Even many small pages
eventually exceed a finite context window; retrieve only what the task needs and
compact retained evidence before reaching that limit.

The Raspberry Pi/public connector is updated only through the authorized official
image release process; local code changes do not deploy it.
