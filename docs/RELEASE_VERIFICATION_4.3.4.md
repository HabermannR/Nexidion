# Local verification — Nexidion 4.3.4 / MCP 1.5.0

Date: 2026-12-15. These are local maintenance-release candidates, not published
images or evidence of a production deployment. The 4.4 platform roadmap remains
separate. Local branches: app `release/4.3.4`, connector `release/1.5.0`.

## Source and dependency checks

| Check | Result |
| --- | --- |
| Full backend suite in built Docker test image / PostgreSQL 18 | 434 passed |
| MCP suite in built test image, network disabled | 38 passed |
| Final focused source retrieval checks | 48 passed |
| Frontend tests | 10 passed |
| Frontend lint | Passed, 8 existing warnings |
| Frontend production build | Passed, existing bundle-size warning |
| npm audit, including development dependencies | Zero known vulnerabilities |
| Locked app/MCP Python runtime audits | Zero known advisories |
| Actual third-party Python packages from built images, including packaging tools | Zero known advisories |
| Installed dependency consistency in all four runtime containers | Passed |
| Runtime source-file hashes versus final worktrees, both architectures | Matched |
| Development backend image build/imports and development Compose validation | Passed |

Security fixes retain the MCP SDK 1.x line (`mcp==1.30.0`). The image's installer
is also locked to a patched version. Runtime and test dependency locks contain
artifact hashes. The frontend builder uses Node 22, matching the patched test
toolchain's supported engines. Backend minimum Python is 3.11; release images use
3.13. No database migration was introduced; the schema head is `b7d3e2a91c40`.

## Runtime image checks

Docker Desktop 29.8.2, local `desktop-linux` engine. AMD64 ran natively; ARM64 ran
under local emulation, reporting `aarch64`. No Raspberry Pi access was used.
The app and connector ran together on an isolated network with a temporary
PostgreSQL 18 instance, synthetic credentials, and synthetic vaults only.

The fixture contained 2,400 index nodes with duplicate/multilingual titles and
deep branches, a working-instructions node, a long Unicode source note, and four
inaccessible nodes in hidden/quarantined subtrees. Another user's vault tested
vault isolation.

The guarded fixture and probe scripts are retained in the MCP repository under
`tests/release/` so the same checks can be repeated against published images.

| Measurement / assertion | AMD64 | ARM64 |
| --- | --- | --- |
| Complete visible traversal | 2,402 IDs, no duplicates or omissions | Same |
| Authenticated tool calls in full traversal probe | 542 | 542 |
| Largest final serialized tool text | 5,120 bytes | 5,120 bytes |
| Largest raw JSON-RPC tool response before any browser guard | 5,679 bytes | 5,679 bytes |
| Real OAuth registration, PKCE login, authenticated reads | Passed | Passed |
| Existing opaque OAuth token after restart | Accepted | Accepted |
| Stdio login and actor-token exchange | Passed | Passed |
| Hidden/quarantine rules and cross-vault denial | Passed | Passed |
| Exact search snippets, passage offsets, versioned continuation | Passed | Passed |
| Served frontend, PDF/image imports, agent imports | Passed | Passed |
| Nested virtualenv/dotenv exclusion from app image | Passed | Passed |

After the final installer-lock and metadata-preview corrections, both final MCP
images were started again against the tested app images. Existing OAuth state was
retained across container replacement. Fresh login, one bounded index page,
search/passages, policy checks, and stdio exchange passed again (9 successful read
calls per architecture; largest raw response 5,664 bytes). Oversized task/asset
preview behavior is also covered by the final Docker test suite.

A final smallest-budget regression uses JSON-escaped titles at the supported
2,048-byte minimum. The index preserves `parent_id` and `has_children` when the
first title needs shortening. Both app images were rebuilt with that fix; the
same authenticated quick probe passed again on each architecture. Final runtime
source hashes match the worktrees, and installed dependency checks pass.

## Retained local runtime candidates

These are Docker Desktop local image IDs, **not published registry manifest
digests**. They must not be copied into production Compose as if already released.

| Local tag | Local image ID |
| --- | --- |
| `nexidion-release-test:4.3.4-amd64` | `sha256:64feeb2a5b8a0bce7eb137db60f415f64697e062d107b6aefb7764aa325c6c5c` |
| `nexidion-release-test:4.3.4-arm64` | `sha256:4d9c2b5a9bf46046e3483172f80df719f5a7e4c46dd3a778b78931ddd3779db2` |
| `nexidion-mcp-release-test:1.5.0-amd64` | `sha256:c8aeb63586859d60cdb3625c3508b644cb7e9e6e78e984fae5a28fc03e3ff774` |
| `nexidion-mcp-release-test:1.5.0-arm64` | `sha256:37878ccda0303e9c9276951a3128a206bb5ba07af234e7b676d4bd3ab6774f1f` |

After verification, the dedicated test containers, three synthetic data volumes,
test network, and extra development/test image tags were removed. The temporary
host PostgreSQL instance was stopped. The four runtime candidate tags above are
retained; private configuration, existing environments, assets, and backups are
preserved. Guarded integration probes remain in the MCP repository.

## Still required before / during the live update

1. Review the local release commits, then authorize publishing official versioned
   AMD64/ARM64 images from reviewed source. Record their registry manifest digests.
2. Pull and smoke-test those published digests locally. Record the actual current
   production image pair and rollback instructions.
3. With production access authorized, take a fresh checksum-verified backup of
   PostgreSQL, managed/legacy assets, configuration, and OAuth state; verify an
   off-device copy before deploying.
4. Update pinned app/task-runner images before MCP. Retain mounts and OAuth state.
   Rollback reverses this order: MCP first, then app/task runner. No DB downgrade
   is needed for this maintenance pair.
5. Refresh MCP client schemas and use a fresh conversation. Verify the public
   authenticated Cloudflare path and Llama Chat with the user's selected model,
   measuring raw response and complete prompt sizes. The local Windows llama.cpp
   endpoint was unavailable for this phase.

Client-wide prompt preflight/compaction is separate work: the server's 5 KiB text
cap cannot bound arbitrary attachments, assistant/user history, tool arguments,
schemas, or unlimited accumulated calls. Do not retry an old oversized chat as
the acceptance test for the new connector.
