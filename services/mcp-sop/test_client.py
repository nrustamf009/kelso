"""Connects to the SOP Copilot MCP server over Streamable HTTP and runs test questions.

Each question has the clause that should come back first, or None when the
procedures do not cover it and the server must answer "no_basis".
"""

import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/mcp"

CASES = [
    ("How far behind a wide-body jet engine must I stay at idle?", "RS-01 §4.2"),
    ("What is the speed limit near a parked aircraft?", "RS-01 §3.1"),
    ("When can we restart loading after lightning?", "WX-02 §1.2"),
    ("How many cones for a wide-body aircraft?", "TA-03 §2.2"),
    ("Can we refuel with passengers on board?", "TA-03 §3.2"),
    ("When do I remove the chocks before pushback?", "TA-03 §2.1"),
    ("What do I do with FOD found near the taxiway?", "RS-01 §5.2"),
    ("Can the boarding bridge be used in strong gusts?", "WX-02 §2.1"),
    ("How often are water breaks in hot weather?", "WX-02 §4"),
    ("Will I be punished for reporting my own mistake?", "RS-01 §6"),
    ("What is the wifi password in the crew room?", None),
    ("How do I book annual leave?", None),
    ("Which airline has the best lounge?", None),
]


def text_of(result) -> dict:
    return json.loads(result.content[0].text)


async def main() -> None:
    async with streamable_http_client(URL) as (read, write, *_):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            tools = await s.list_tools()
            print("server:", init.server_info.name, "| tools:", [t.name for t in tools.tools])
            ok = 0
            for q, expected in CASES:
                r = text_of(await s.call_tool("search_sop", {"query": q}))
                top = r["results"][0]["citation"] if r["results"] else None
                score = r["results"][0]["score"] if r["results"] else None
                if expected is None:
                    passed = r["status"] == "no_basis"
                else:
                    passed = top is not None and top.startswith(f"[{expected},")
                ok += passed
                print(f"{'PASS' if passed else 'FAIL'} | {q[:55]:55} | {r['status']:8} | {top} {score}")
            print(f"\n{ok}/{len(CASES)} passed")
            c = text_of(await s.call_tool("get_clause", {"doc_id": "rs-01", "clause": "4.2"}))
            print("get_clause:", c["citation"], c["text"][:80], "...")


asyncio.run(main())
