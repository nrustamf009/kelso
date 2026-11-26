# Rules for working in this repository

Read ARCHITECTURE.md before changing anything. Work phase by phase from docs/PLAN.md.

## Hard rules
1. **Clean room.** Never add employer or airport data, code, forms, screenshots, logos or brand colors. Only synthetic data (files start with "DEMO - synthetic content") and public documents with a source URL.
2. **Names.** Do not use "Thunderbird", "Thunderbolt", "Mozilla" or any airport or company name in product names, package names, logos or domains. "Works with Thunderbolt" in docs is fine.
3. **No clause, no answer.** Never lower a retrieval threshold just to pass an eval. Fix retrieval or say the eval failed.
4. **Tier 2 and 3 data goes to local models only.** Any code path that could send tier 2+ data to a cloud provider must raise, and must have a test.
5. **Audit every AI call** through `services/gateway`. No direct model SDK calls in services or the web app.
6. **Read tools carry `readOnlyHint`, write tools never do.** Thunderbolt's hosted agent relies on this.
7. **Human confirms.** AI output is stored as a suggestion (`ai_value`) until a person confirms it (`human_value`).

## Conventions
- Python: 3.12+, `uv`, `ruff`, `pytest`. MCP Python SDK 2.x (`from mcp.server.mcpserver import MCPServer`; fields are snake_case).
- Web: Node 24, Next.js App Router, TypeScript strict, Tailwind, zod, Playwright. Read `node_modules/next/dist/docs/` first: the installed Next.js may differ from training data.
- Design tokens and screen specs: ARCHITECTURE.md §7. Severity is never color alone.
- Each phase ends with `make test` and `make eval` green and a short note in docs/PLAN.md under "Progress".

## Progress
- Phase 0: done. Monorepo, `make test/eval/dev/data`, CI workflow, taxonomy, 200 seeded synthetic incidents.
- Phase 1: mostly done. `services/gateway` (tiers, hash-chained audit, PII masking, any-llm door);
  mcp-sop v0.2 with coverage gate, hybrid retrieval code, `answer_question` with verifier, 65-question eval.
  Eval BM25-only: 93.3% covered, 0 false answers. Open: run with real embeddings (target 95%, other
  languages), run model mode against a real local model, PDF/DOCX ingestion test with a sample file.
