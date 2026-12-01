"""Minimal MCP JSON-RPC client; actual tool calls over stdio, fixture Gmail data."""
import json, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVERS = {"lifeledger": "lifeledger.py", "gmail_demo": "gmail_demo.py"}


class ToolError(Exception):
    def __init__(self, code):
        self.code = code


def call_mcp(server, name, args=None, *, actor_id=None):
    if server not in SERVERS:
        raise ValueError("Unknown MCP server")
    path = ROOT / "backend" / "mcp_servers" / SERVERS[server]
    params = {"name": name, "arguments": args or {}}
    if server == "lifeledger":
        if actor_id is None:
            raise ToolError(-32001)
        # The API constructs this metadata separately from tool arguments.
        params["_meta"] = {"lifeanchor/actor_id": str(actor_id)}
    commands = [
        {"jsonrpc":"2.0","id":1,"method":"initialize",
         "params":{"protocolVersion":"2024-11-05","capabilities":{},
                   "clientInfo":{"name":"LifeAnchor","version":"0.1"}}},
        {"jsonrpc":"2.0","method":"notifications/initialized","params":{}},
        {"jsonrpc":"2.0","id":2,"method":"tools/call","params":params}
    ]
    # The MCP server inherits DATABASE_URL. Never replace production storage
    # with a process-local SQLite file.
    env=dict(os.environ)
    for secret_name in ("JWT_SECRET", "INTERNAL_SERVICE_TOKEN"):
        env.pop(secret_name, None)
    env["PYTHONPATH"] = os.pathsep.join(
        value for value in (str(ROOT), env.get("PYTHONPATH", "")) if value
    )
    proc=subprocess.run([sys.executable,str(path)],
        input="\n".join(json.dumps(x) for x in commands)+"\n",
        text=True,capture_output=True,timeout=15,env=env)
    if proc.returncode:
        raise ToolError(-32000)
    responses=[json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    msg=next((x for x in responses if x.get("id")==2),{})
    if "error" in msg:
        code = -32602 if server == "gmail_demo" else msg["error"].get("code", -32000)
        raise ToolError(code)
    result=msg.get("result",{})
    if result.get("isError"):
        raise ToolError(-32000)
    return json.loads(result["content"][0]["text"])
