# Clearway (working name)

Self-hosted frontline copilot for airport ground operations: cited answers from procedures, incident reports by voice and photo, patterns for supervisors. Data stays inside the airport, any model can be used, a human approves every AI output, every AI action is logged. Works with Thunderbolt and any MCP client.

Prototype for the Airports for Innovation 2nd Joint Call, Challenge 1. All data in this repository is synthetic.

- Architecture: [ARCHITECTURE.md](ARCHITECTURE.md)
- Build plan with Claude Code prompts: [docs/PLAN.md](docs/PLAN.md)
- Working rules: [CLAUDE.md](CLAUDE.md)
- First service: [services/mcp-sop](services/mcp-sop) (runs today: `python server.py`, then `python test_client.py`)
