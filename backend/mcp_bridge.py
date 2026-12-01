"""Minimal MCP JSON-RPC client with separate process environments per server."""
import json, os, subprocess, sys
from pathlib import Path
from .gmail_contract import is_readonly_gmail_tool

ROOT = Path(__file__).resolve().parents[1]
SERVERS = {"lifeledger": "lifeledger.py", "gmail_demo": "gmail_demo.py", "gmail": "gmail.py",
           "gmail_live": "gmail.py"}
_RUNTIME_ENV_KEYS = {"PATH", "SYSTEMROOT", "COMSPEC", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL",
                     "PYTHONUTF8", "PYTHONIOENCODING"}
_LEDGER_ENV_KEYS = {"DATABASE_URL", "APP_ENV", "DB_POOL_SIZE", "DB_MAX_OVERFLOW",
                    "DB_POOL_RECYCLE_SECONDS", "DB_CONNECT_TIMEOUT_SECONDS"}
_GMAIL_LIVE_ENV_KEYS = {"GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN",
                       "GMAIL_MAILBOX_OWNER_ID", "LIFEANCHOR_GMAIL_TEST_MAILBOX"}


class ToolError(Exception):
    def __init__(self, code):
        self.code = code


def call_mcp(server, name, args=None, *, actor_id=None):
    if server not in SERVERS:
        raise ValueError("Unknown MCP server")
    if server != "lifeledger" and not is_readonly_gmail_tool(name):
        raise ToolError(-32602)
    path = ROOT / "backend" / "mcp_servers" / SERVERS[server]
    params = {"name": name, "arguments": args or {}}
    if server in {"lifeledger", "gmail", "gmail_live"}:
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
    if server == "gmail_live":
        if os.getenv("GMAIL_MODE", "demo") != "live":
            raise ToolError(-32000)
        if str(actor_id) != os.getenv("GMAIL_MAILBOX_OWNER_ID"):
            raise ToolError(-32003)
    extra_keys = {"lifeledger": _LEDGER_ENV_KEYS, "gmail_live": _GMAIL_LIVE_ENV_KEYS}
    keys = _RUNTIME_ENV_KEYS | extra_keys.get(server, set())
    env = {key: value for key, value in os.environ.items() if key.upper() in keys}
    env.update(PYTHONPATH=str(ROOT), LIFEANCHOR_MCP_CHILD="1")
    if server == "gmail_live":
        env.update(GMAIL_MODE="live", LIFEANCHOR_GMAIL_MODE="live")
    elif server != "lifeledger":
        env.update(GMAIL_MODE="demo", LIFEANCHOR_GMAIL_MODE="fixture")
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
