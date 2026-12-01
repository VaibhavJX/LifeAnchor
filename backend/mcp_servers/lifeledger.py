"""LifeLedger: persistent responsibility-case MCP server (PostgreSQL/RDS or SQLite + JSON-RPC over stdio)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

DB = Path(os.environ.get("LIFEANCHOR_DB", Path(__file__).resolve().parents[2] / "data" / "lifeanchor.sqlite3"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_pg() -> bool:
    return bool(os.environ.get("DATABASE_URL", "").strip() or os.environ.get("PGHOST", "").strip())


def _q(sql: str, is_pg: bool) -> str:
    return sql.replace("?", "%s") if is_pg else sql


def connect() -> tuple[Any, bool]:
    """Open a database connection (PostgreSQL if DATABASE_URL or PGHOST is set, else SQLite)."""
    db_url = os.environ.get("DATABASE_URL", "").strip()
    pg_host = os.environ.get("PGHOST", "").strip()
    if db_url or pg_host:
        import psycopg
        from psycopg.rows import dict_row

        con = psycopg.connect(db_url, row_factory=dict_row) if db_url else psycopg.connect(row_factory=dict_row)
        with con.cursor() as cur:
            cur.execute(
                """CREATE TABLE IF NOT EXISTS cases(
                seq BIGSERIAL,
                id TEXT PRIMARY KEY,title TEXT NOT NULL,category TEXT,description TEXT,
                status TEXT,amount INTEGER,order_id TEXT,merchant TEXT,source_ref TEXT,
                source_type TEXT,due_at TEXT,next_check_at TEXT,user_confirmed INTEGER DEFAULT 0,
                evidence TEXT DEFAULT '[]', timeline TEXT DEFAULT '[]')"""
            )
            cur.execute(
                """CREATE TABLE IF NOT EXISTS actions(
                seq BIGSERIAL,
                id TEXT PRIMARY KEY,case_id TEXT,body TEXT,status TEXT DEFAULT 'pending')"""
            )
        con.commit()
        return con, True

    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS cases(
        id TEXT PRIMARY KEY,title TEXT NOT NULL,category TEXT,description TEXT,
        status TEXT,amount INTEGER,order_id TEXT,merchant TEXT,source_ref TEXT,
        source_type TEXT,due_at TEXT,next_check_at TEXT,user_confirmed INTEGER DEFAULT 0,
        evidence TEXT DEFAULT '[]', timeline TEXT DEFAULT '[]')"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS actions(
        id TEXT PRIMARY KEY,case_id TEXT,body TEXT,status TEXT DEFAULT 'pending')"""
    )
    con.commit()
    return con, False


def _fetchall(con: Any, is_pg: bool, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
    q = _q(sql, is_pg)
    if is_pg:
        with con.cursor() as cur:
            cur.execute(q, params)
            return list(cur.fetchall())
    return list(con.execute(q, params).fetchall())


def _fetchone(con: Any, is_pg: bool, sql: str, params: tuple[Any, ...] = ()) -> Any:
    q = _q(sql, is_pg)
    if is_pg:
        with con.cursor() as cur:
            cur.execute(q, params)
            return cur.fetchone()
    return con.execute(q, params).fetchone()


def _exec(con: Any, is_pg: bool, sql: str, params: tuple[Any, ...] = ()) -> None:
    q = _q(sql, is_pg)
    if is_pg:
        with con.cursor() as cur:
            cur.execute(q, params)
    else:
        con.execute(q, params)


def row(x: Any) -> dict[str, Any]:
    d = dict(x)
    d.pop("seq", None)
    d["evidence"] = json.loads(d["evidence"])
    d["timeline"] = json.loads(d["timeline"])
    return d


def case(con: Any, is_pg: bool, cid: str) -> dict[str, Any]:
    x = _fetchone(con, is_pg, "SELECT * FROM cases WHERE id=?", (cid,))
    if not x:
        raise ValueError("Case not found")
    return row(x)


def save(con: Any, is_pg: bool, c: dict[str, Any]) -> None:
    _exec(
        con,
        is_pg,
        "UPDATE cases SET status=?,evidence=?,timeline=?,user_confirmed=? WHERE id=?",
        (c["status"], json.dumps(c["evidence"]), json.dumps(c["timeline"]), c["user_confirmed"], c["id"]),
    )
    con.commit()


def event(c: dict[str, Any], label: str, detail: str) -> None:
    c["timeline"].append({"time": now(), "label": label, "detail": detail})


def _compute_sla_status(c: dict[str, Any], as_of: date) -> dict[str, Any]:
    """Evaluate silent-breach SLA drift for a single case against its due_at date."""
    due_raw = (c.get("due_at") or "").strip()
    if not due_raw:
        return {
            "case_id": c["id"],
            "title": c["title"],
            "status": c["status"],
            "due_at": None,
            "days_overdue": 0,
            "sla_state": "no_deadline",
            "escalation_tier": 0,
            "recommended_action": "Add a target deadline to enable silent-breach tracking.",
        }
    try:
        due_date = date.fromisoformat(due_raw[:10])
    except ValueError:
        return {
            "case_id": c["id"],
            "title": c["title"],
            "status": c["status"],
            "due_at": due_raw,
            "days_overdue": 0,
            "sla_state": "invalid_deadline",
            "escalation_tier": 0,
            "recommended_action": "Use YYYY-MM-DD format for due_at.",
        }

    days_overdue = (as_of - due_date).days
    if days_overdue <= 0:
        sla_state, tier, action = "on_track", 0, "Within promised window; monitor normally."
    elif days_overdue <= 3:
        sla_state, tier, action = (
            "soft_breach",
            1,
            f"Silent breach ({days_overdue}d overdue): prepare a polite status check-in.",
        )
    elif days_overdue <= 7:
        sla_state, tier, action = (
            "escalation_needed",
            2,
            f"SLA drift ({days_overdue}d overdue): send formal reference-cited follow-up.",
        )
    else:
        sla_state, tier, action = (
            "dispute_warning",
            3,
            f"Severe SLA breach ({days_overdue}d overdue): prepare final notice / bank dispute.",
        )

    return {
        "case_id": c["id"],
        "title": c["title"],
        "status": c["status"],
        "due_at": due_raw,
        "days_overdue": max(0, days_overdue),
        "sla_state": sla_state,
        "escalation_tier": tier,
        "recommended_action": action,
    }


def execute(name: str, a: dict[str, Any]) -> dict[str, Any]:
    con, is_pg = connect()
    order_col = "seq" if is_pg else "rowid"
    try:
        if name == "get_cases":
            cases = [row(x) for x in _fetchall(con, is_pg, f"SELECT * FROM cases ORDER BY {order_col} DESC")]
            actions = []
            for x in _fetchall(con, is_pg, f"SELECT * FROM actions ORDER BY {order_col} DESC"):
                d = dict(x)
                d.pop("seq", None)
                actions.append(d)
            return {"cases": cases, "actions": actions}
        if name == "create_life_case":
            cid = "LA-" + uuid.uuid4().hex[:8].upper()
            c = {
                "id": cid,
                "title": a["title"],
                "category": a.get("category", "personal"),
                "description": a.get("description", ""),
                "status": "open",
                "amount": a.get("amount"),
                "order_id": a.get("order_id"),
                "merchant": a.get("merchant"),
                "source_ref": a.get("source_ref", "user"),
                "source_type": a.get("source_type", "manual"),
                "due_at": a.get("due_at"),
                "next_check_at": a.get("next_check_at"),
                "user_confirmed": 0,
                "evidence": [],
                "timeline": [],
            }
            event(c, "Case created", "Responsibility saved with source and deadline")
            cols = list(c)
            vals = tuple(json.dumps(c[x]) if x in ("evidence", "timeline") else c[x] for x in cols)
            placeholders = ",".join("?" for _ in vals)
            _exec(con, is_pg, f"INSERT INTO cases ({','.join(cols)}) VALUES ({placeholders})", vals)
            con.commit()
            return {"case_id": cid, "status": "open"}
        if name == "reset_demo":
            _exec(con, is_pg, "DELETE FROM actions")
            _exec(con, is_pg, "DELETE FROM cases")
            con.commit()
            return {"reset": True}
        if name == "evaluate_sla_drift":
            as_of_raw = (a.get("as_of") or "").strip()
            as_of = date.fromisoformat(as_of_raw[:10]) if as_of_raw else datetime.now(timezone.utc).date()
            target_cid = a.get("case_id")
            record_events = bool(a.get("record_events", False))
            if target_cid:
                rows = [case(con, is_pg, target_cid)]
            else:
                rows = [row(x) for x in _fetchall(con, is_pg, f"SELECT * FROM cases ORDER BY {order_col} DESC")]

            evaluations = []
            breached_count = 0
            max_tier = 0
            for c_item in rows:
                if c_item.get("status") == "resolved":
                    continue
                sla = _compute_sla_status(c_item, as_of)
                evaluations.append(sla)
                if sla["escalation_tier"] > 0:
                    breached_count += 1
                    max_tier = max(max_tier, sla["escalation_tier"])
                    if record_events:
                        if c_item["status"] == "open":
                            c_item["status"] = "waiting"
                        event(
                            c_item,
                            f"SLA drift (Tier {sla['escalation_tier']})",
                            sla["recommended_action"],
                        )
                        save(con, is_pg, c_item)
            return {
                "as_of": as_of.isoformat(),
                "summary": {
                    "total_checked": len(evaluations),
                    "breached_count": breached_count,
                    "max_tier": max_tier,
                },
                "cases": evaluations,
            }
        cid = a.get("case_id", "")
        c = case(con, is_pg, cid)
        if name == "record_followup_check":
            em = a.get("email")
            order_mismatch = bool(c.get("order_id") and em and em.get("order_id") and str(em["order_id"]) != str(c["order_id"]))
            amount_mismatch = bool(c.get("amount") is not None and em and em.get("amount") is not None and em["amount"] != c["amount"])
            intent = (em or {}).get("intent") or (em or {}).get("refund_status") or "general_update"
            summary = (em or {}).get("meaning_summary") or ""
            if not em:
                c["status"] = "waiting"
                result = "No new email update found in Gmail."
            elif order_mismatch or amount_mismatch:
                c["status"] = "waiting"
                c["evidence"].append(
                    {
                        "source_ref": em.get("id"),
                        "type": "mismatch_order_or_amount",
                        "subject": em.get("subject", ""),
                        "summary": f"Mismatch (order={em.get('order_id')}, amount={em.get('amount')})",
                        "observed_at": now(),
                    }
                )
                result = "Confirmation mismatch (order ID or amount differs). Keep case open."
            elif intent == "refund_denied":
                c["status"] = "waiting"
                c["evidence"].append(
                    {
                        "source_ref": em.get("id"),
                        "type": "refund_denied",
                        "subject": em.get("subject", ""),
                        "summary": summary,
                        "observed_at": now(),
                    }
                )
                result = f"Refund denied/rejected: {summary or 'Prepare an escalation draft.'}"
            elif intent in ("refund_issued", "merchant_refund_issued", "bank_credited"):
                c["status"] = "awaiting_user_confirmation"
                c["evidence"].append(
                    {
                        "source_ref": em.get("id"),
                        "type": intent,
                        "subject": em.get("subject", ""),
                        "summary": summary,
                        "observed_at": now(),
                    }
                )
                result = f"Matching confirmation ({intent.replace('_', ' ')}): {summary or 'Confirm only after funds reach your account.'}"
            else:
                c["status"] = "waiting"
                c["evidence"].append(
                    {
                        "source_ref": em.get("id"),
                        "type": intent,
                        "subject": em.get("subject", ""),
                        "summary": summary,
                        "observed_at": now(),
                    }
                )
                result = f"Email update ({intent.replace('_', ' ')}): {summary or 'Refund not yet issued; keep case open.'}"
            event(c, "Follow-up checked", result)
            save(con, is_pg, c)
            return {"status": c["status"], "intent": intent if em else "none", "summary": summary, "message": result}
        if name == "prepare_followup_draft":
            aid = "ACT-" + uuid.uuid4().hex[:8].upper()
            tier = a.get("escalation_tier")
            if tier is None:
                tier = _compute_sla_status(c, datetime.now(timezone.utc).date())["escalation_tier"]
            order_ref = c.get("order_id") or "unknown"
            amount_txt = f" (amount: {c['amount']})" if c.get("amount") is not None else ""
            due_txt = f" promised by {c['due_at']}" if c.get("due_at") else ""
            if a.get("body"):
                body = str(a["body"]).strip()
            elif int(tier) >= 3:
                body = (
                    f"FINAL NOTICE: Order #{order_ref}{amount_txt} is overdue{due_txt} with no verified receipt. "
                    "Please confirm resolution within 48 hours, or I will initiate a formal payment dispute."
                )
            elif int(tier) == 2:
                body = (
                    f"Formal follow-up regarding order #{order_ref}{amount_txt}: the expected SLA{due_txt} has passed "
                    "without confirmation. Please share the refund reference number and updated timeline."
                )
            else:
                body = (
                    f"Hello, I am following up on order #{order_ref}{amount_txt} and my pending refund. "
                    "Could you please confirm the current status? Thank you."
                )
            _exec(con, is_pg, "INSERT INTO actions(id,case_id,body,status) VALUES (?,?,?,?)", (aid, cid, body, "pending"))
            con.commit()
            event(c, f"Draft prepared (Tier {int(tier)})", "Email requires approval; no email has been sent")
            save(con, is_pg, c)
            return {"action_id": aid, "body": body, "escalation_tier": int(tier), "status": "pending", "sent": False}
        if name == "review_draft":
            act = _fetchone(con, is_pg, "SELECT * FROM actions WHERE id=? AND case_id=?", (a["action_id"], cid))
            if not act:
                raise ValueError("Action not found")
            decision = a.get("decision")
            if decision not in ("approve", "reject"):
                raise ValueError("Invalid decision")
            status = "approved_not_sent" if decision == "approve" else "rejected"
            _exec(con, is_pg, "UPDATE actions SET status=? WHERE id=?", (status, act["id"]))
            con.commit()
            event(c, "Draft reviewed", "Approval recorded; no external email sent" if decision == "approve" else "Draft rejected")
            save(con, is_pg, c)
            return {"status": status, "sent": False}
        if name == "record_draft_delivery":
            act = _fetchone(con, is_pg, "SELECT * FROM actions WHERE id=? AND case_id=?", (a["action_id"], cid))
            if not act:
                raise ValueError("Action not found")
            mode = a.get("mode", "sent")
            if mode not in ("draft", "sent"):
                raise ValueError("Invalid delivery mode")
            new_status = "sent" if mode == "sent" else "gmail_draft_created"
            _exec(con, is_pg, "UPDATE actions SET status=? WHERE id=?", (new_status, act["id"]))
            con.commit()
            recipient = a.get("to") or "recipient"
            ref_id = a.get("message_id") or a.get("draft_id") or ""
            if mode == "sent":
                if c["status"] == "open":
                    c["status"] = "waiting"
                event(c, "Email sent via Gmail", f"Sent to {recipient} (id: {ref_id})")
            else:
                event(c, "Saved to Gmail Drafts", f"Draft for {recipient} (id: {ref_id})")
            save(con, is_pg, c)
            return {"status": new_status, "sent": mode == "sent", "case_status": c["status"]}
        if name == "verify_completion":
            valid_evidence = [e for e in c["evidence"] if e.get("type") != "mismatch_order_or_amount"]
            if not valid_evidence:
                return {"status": c["status"], "verified": False, "reason": "No matching confirmation evidence yet"}
            if not a.get("user_confirmed"):
                return {"status": c["status"], "verified": False, "reason": "User receipt confirmation needed"}
            c["user_confirmed"] = 1
            c["status"] = "resolved"
            event(c, "Verified", "Matching merchant evidence + user confirmed receipt")
            save(con, is_pg, c)
            return {"status": "resolved", "verified": True}
        raise ValueError("Tool not found")
    finally:
        con.close()


NAMES = [
    "get_cases",
    "create_life_case",
    "record_followup_check",
    "prepare_followup_draft",
    "review_draft",
    "record_draft_delivery",
    "verify_completion",
    "evaluate_sla_drift",
    "reset_demo",
]


def respond(msg: dict[str, Any]) -> None:
    mid = msg.get("id")
    if mid is None:
        return
    try:
        method = msg.get("method")
        if method == "initialize":
            r = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "LifeLedger", "version": "0.2"}}
        elif method == "tools/list":
            r = {"tools": [{"name": n, "description": n.replace("_", " "), "inputSchema": {"type": "object", "additionalProperties": True}} for n in NAMES]}
        elif method == "tools/call":
            p = msg.get("params", {})
            r = {"content": [{"type": "text", "text": json.dumps(execute(p.get("name", ""), p.get("arguments", {})))}]}
        else:
            raise ValueError("Unknown MCP method")
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": r}), flush=True)
    except Exception as exc:
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(exc)}}), flush=True)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            respond(json.loads(line))
        except Exception:
            pass
