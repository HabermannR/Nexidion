# Nexidion 4.3.4 / MCP 1.5.0 — maintenance release checklist

Keep this release focused on context-safe retrieval, compatible security fixes,
and the packaging/validation necessary to ship them. The 4.4 platform roadmap
remains in [TODO_4.4.md](TODO_4.4.md).

## Source and contracts

- [x] Add source-paginated index/search/history and exact versioned passages.
- [x] Bound complete UTF-8 read responses; preserve access filtering and writes.
- [x] Document response-shape migration, small defaults, and client schema refresh.
- [x] Version the app as 4.3.4 and MCP as 1.5.0; add coordinated release notes.
- [x] Patch audited dependencies while retaining MCP SDK 1.x.
- [x] Commit hash-locked Python dependencies and consume them in release images.
- [x] Fix recursive Docker exclusions and align the frontend builder with its Node requirement.

## Local release gates

- [x] Full final backend regression suite inside the corrected Docker test image: 434 passed.
- [x] MCP auth, OAuth, contracts, HTTP transport, and byte-budget tests inside its test image: 38 passed.
- [x] Frontend tests, lint, production build: 10 tests passed; existing warnings remain.
- [x] Locked Python runtime audits and npm audit: zero known vulnerabilities.
- [x] Complete final focused retrieval checks for review fixes: 48 passed.
- [x] Build and smoke-test AMD64 and ARM64 app/MCP Docker images together; ARM64 ran under local emulation.
- [x] Verify OAuth login, restart persistence, stdio actor exchange, policies, exact
  passages, and a complete 2,400-node traversal from the built images.
- [x] Build corrected backend development/test images and validate development Compose.
- [x] Audit actual installed image packages, including the patched MCP pip installer: zero known advisories.
- [x] Save [verification evidence](docs/RELEASE_VERIFICATION_4.3.4.md) and organize local release branches/commits.

## Official release and production — still pending

- [ ] Review/approve source commits and publish official app/MCP versioned images
  for AMD64 and ARM64. Record immutable manifest digests.
- [ ] Pull and verify the published digests locally; record paired rollback images.
- [ ] Authorize production access, take fresh verified backups with an off-device
  copy, then deliberately update the pinned production images (app/task runner first).
- [ ] Refresh MCP connections; test a fresh Llama Chat conversation through the
  public Cloudflare endpoint, including raw result sizes and complete prompt size.
- [ ] Record deployment health/version/schema checks and final live digests.

The live Raspberry Pi, Docker stack, Cloudflare, and Caddy have not been changed by
this preparation. A complete prompt token budget in Llama Chat remains client work;
server response caps cannot bound arbitrary attachments/history or unlimited calls.
