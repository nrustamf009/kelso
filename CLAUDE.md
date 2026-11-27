# Rules for working in this repository

Read ARCHITECTURE.md (v2) before changing anything. Work day by day from docs/PLAN.md.

## Hard rules
1. **Clean room.** Never add employer or airport data, code, forms, screenshots, logos or brand colors. Use public regulations with a source URL, or content marked "DEMO - synthetic content" / "fictional".
2. **Names.** The product has no name yet. Do not use "Clearway", "Wingwalker", "Thunderbird", "Thunderbolt", "Mozilla", "Copilot" or any airport or company name in product names, package names, logos or domains. "Works with Thunderbolt" in docs is fine.
3. **No clause, no answer.** Never lower a retrieval threshold just to pass an eval. Fix retrieval or say the eval failed.
4. **Tier 2 and 3 data goes to local models only.** Any path that could send it to a cloud provider must raise, with a test.
5. **Audit every AI call** through `services/gateway`. No direct model SDK calls elsewhere.
6. **Read tools carry `readOnlyHint`, write tools never do.** Thunderbolt's hosted agent relies on this.
7. **No personal data in v2.** Incident reporting is phase 2. Do not add reporter names, badges or photos.
8. **Licences.** EUR-Lex/EASA text may be reused with attribution. Transport Canada text: non-commercial demo only. Never ingest IATA IGOM or airline manuals.

## Conventions
- Python 3.12+, `ruff`, `pytest`. MCP Python SDK 2.x (`from mcp.server.mcpserver import MCPServer`; fields are snake_case). Server runs under uvicorn via `app()`.
- Web: Node 24, Next.js App Router, TypeScript strict, Tailwind, Playwright. Read `node_modules/next/dist/docs/` first.
- Each day ends with `make test` and `make eval` green and a line in docs/PLAN.md under "Progress".

## Progress
- v1 phase 0 and most of phase 1 done. v2 scope adopted 2026-11-27: bearer auth, question_stats, audit anchors; 39 tests.
- Next: day 0 blockers (Terms sections 3–4, 6), then EASA corpus.
