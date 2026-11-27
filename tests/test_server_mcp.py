"""Starts mcp-sop as a real HTTP server and talks to it like Thunderbolt would."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "test-token-123"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mcp")
    port = free_port()
    env = {**os.environ, "SOP_PORT": str(port), "CLEARWAY_AUDIT_DB": str(tmp / "audit.db"),
           "CLEARWAY_DATA_DB": str(tmp / "data.db"), "CLEARWAY_MODEL": "extractive", "SOP_TOKEN": TOKEN,
           "CLEARWAY_AUDIT_ANCHORS": str(tmp / "anchors.jsonl"),
           "PYTHONPATH": str(ROOT / "services" / "gateway")}
    log = open(tmp / "server.log", "w")  # noqa: SIM115
    proc = subprocess.Popen([sys.executable, str(ROOT / "services" / "mcp-sop" / "server.py")], env=env,
                            stdout=log, stderr=subprocess.STDOUT, cwd=tmp)
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(timeout=10)
    log.close()


def call(url, tool, args=None, list_tools=False, token=TOKEN):
    async def run():
        client = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"} if token else None)
        async with client, streamable_http_client(url, http_client=client) as (r, w, *_), ClientSession(r, w) as s:
            await s.initialize()
            if list_tools:
                return (await s.list_tools()).tools
            res = await s.call_tool(tool, args or {})
            return json.loads(res.content[0].text)
    return asyncio.run(run())


def test_read_tools_are_marked_read_only(server):
    tools = {t.name: t for t in call(server, None, list_tools=True)}
    for name in ("search_sop", "answer_question", "get_clause", "list_documents", "list_gaps", "verify_audit"):
        assert tools[name].annotations.read_only_hint is True, name
    assert not (tools["report_gap"].annotations and tools["report_gap"].annotations.read_only_hint)


def test_answer_with_citation(server):
    r = call(server, "answer_question", {"question": "When can we restart loading after lightning?"})
    assert r["status"] == "ok" and r["citations"] == ["[WX-02 §1.2, v3.0]"] and "15 minutes" in r["answer"]


def test_not_covered_logs_gap_and_audit_chain_holds(server):
    r = call(server, "answer_question", {"question": "What is the wifi password in the crew room?"})
    assert r["status"] == "no_basis"
    gaps = call(server, "list_gaps")["gaps"]
    assert any("wifi" in g["question"] for g in gaps)
    v = call(server, "verify_audit")
    assert v["ok"] and v["events"] >= 2


def test_rejects_requests_without_token(server):
    import httpx2

    r = httpx2.post(server, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401
    with pytest.raises(Exception):  # noqa: B017 - any transport error is a refusal
        call(server, "list_documents", token="wrong")


def test_question_stats_counts_clauses_without_text(server):
    call(server, "answer_question", {"question": "How many cones for a wide-body aircraft?"})
    call(server, "answer_question", {"question": "Where do the safety cones go on a wide-body?"})
    st = call(server, "question_stats")
    assert st["questions"] >= 3 and st["not_covered"] >= 1
    assert any(c["citation"] == "[TA-03 §2.2, v1.4]" and c["questions"] >= 2 for c in st["top_clauses"])
    assert "cones" not in json.dumps(st)  # no question text leaks into stats
