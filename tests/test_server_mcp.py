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
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mcp")
    port = free_port()
    env = {**os.environ, "SOP_PORT": str(port), "CLEARWAY_AUDIT_DB": str(tmp / "audit.db"),
           "CLEARWAY_DATA_DB": str(tmp / "data.db"), "CLEARWAY_MODEL": "extractive",
           "PYTHONPATH": str(ROOT / "services" / "gateway")}
    proc = subprocess.Popen([sys.executable, str(ROOT / "services" / "mcp-sop" / "server.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(timeout=10)


def call(url, tool, args=None, list_tools=False):
    async def run():
        async with streamable_http_client(url) as (r, w, *_):
            async with ClientSession(r, w) as s:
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
