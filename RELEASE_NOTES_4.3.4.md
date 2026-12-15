# Nexidion 4.3.4 — small, resumable MCP reads

**Prepared locally; not published or deployed.** This maintenance release supports
MCP **1.5.0** and keeps the larger 4.4 roadmap separate.

- Add explicit compact REST formats for one-level index pages, ranked search
  pages, exact source passages, version metadata, and small batches.
- Apply vault permissions and inherited AI/quarantine policies in SQL before
  index/search pagination. Cursors are signed, scoped to user/vault/filters, and
  recheck access on every page. Hidden nodes do not affect child indicators.
- Fetch passages with database substrings and return source versions/offsets.
  Continuation detects version changes; historical source remains accessible only
  under the node's current permissions.
- Enforce a configurable UTF-8 response budget, including metadata and cursors.
  Context bundles support the same source-side cap.
- Keep the human UI's existing tree/list/full-note shapes and existing writes.
- Make snippet selection practical for notes with many repeated search hits.
- Patch audited Python/browser/build dependencies, hash-lock the Python runtime,
  and build the frontend with a supported Node version. Backend Python minimum is
  3.11; the release image uses 3.13. The frontend toolchain requires Node 22.12+
  on its supported release lines, as declared in its package metadata.
- Exclude nested virtualenvs, dotenv files, dependency directories, and Python
  caches from Docker contexts.
- Repair backend development/test Dockerfiles and Compose build contexts to use
  the committed runtime and test locks instead of removed requirements files.

## Upgrade and rollback

No database migration is added; the schema head remains `b7d3e2a91c40`.
Upgrade the app and task-runner image to 4.3.4 **before** MCP 1.5.0. Preserve asset
mounts, database volumes, secrets, and MCP OAuth state.

Before production changes, make a fresh, checksum-verified backup of PostgreSQL,
managed assets, legacy images, Compose/configuration, and MCP state, including an
off-device copy. Publish official AMD64/ARM64 images from reviewed commits, verify
the published images by digest locally, record rollback digests, and deploy only
after authorization. Keep Caddy/Cloudflare configuration out of this update.

Rollback MCP to 1.4.0 **before** reverting the app/task runner to 4.3.3. No database
downgrade is needed for this pair. Refresh client tool schemas after either change.

See [the compact read API](docs/paged_reads.md) and [the release checklist](TODO_4.3.4.md).
Local Docker verification is recorded in [the evidence report](docs/RELEASE_VERIFICATION_4.3.4.md).
