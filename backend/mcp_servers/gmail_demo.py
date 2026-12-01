"""MCP server with TEST FIXTURES, not a live Gmail integration."""
import sys,json,re
RETURN={"id":"mail-return-1042","subject":"Return accepted — Order #1042",
        "merchant":"Example Store","order_id":"1042","amount":2499,
        "expected_date":"2026-11-23","body":"Refund expected by 23 Nov for order #1042."}

# These messages exercise the canonical MCP calls over stdio using synthetic data.
MESSAGES = {
    "mail-return-1042": {
        "subject": "Return accepted for order #1042",
        "body": "We accepted your headphone return for order #1042. The INR 2,499 refund is due by 2026-11-23.",
        "sender_domain": "merchant.example.com", "date": "2026-11-21T10:00:00Z",
    },
    "mail-1042-issued": {
        "subject": "Refund issued for order #1042",
        "body": "We issued INR 2,499 for order #1042 on 2026-11-23, refund reference REF-1042.",
        "sender_domain": "merchant.example.com", "date": "2026-11-23T10:00:00Z",
    },
    "mail-credit-unrelated": {
        "subject": "Bank alert for order #9999", "body": "INR 2,499 credited for order #9999, transaction OTHER-9999.",
        "sender_domain": "bank.example.com", "date": "2026-11-23T12:00:00Z",
    },
    "mail-credit-matching": {
        "subject": "Matching bank credit for order #1042",
        "body": "INR 2,499 was credited for order #1042 on 2026-11-24, transaction reference REF-1042.",
        "sender_domain": "bank.example.com", "date": "2026-11-24T10:00:00Z",
    },
}
TOOLS={
 "search_return_email":{"description":"Find a demonstration return email","inputSchema":{"type":"object","properties":{"query":{"type":"string"}}}},
 "check_refund_update":{"description":"Test refund follow-up with simulated outcomes","inputSchema":{"type":"object","properties":{"scenario":{"type":"string"}}}},
 "search_emails":{"description":"Find synthetic messages for a bounded case query","inputSchema":{"type":"object","properties":{"query":{"type":"string"},"max_results":{"type":"integer","minimum":1,"maximum":8}},"required":["query"],"additionalProperties":False}},
 "get_email_details":{"description":"Read a synthetic message by ID","inputSchema":{"type":"object","properties":{"message_id":{"type":"string"}},"required":["message_id"],"additionalProperties":False}},
}
def execute(name,args):
    if name == "search_emails":
        query = args.get("query", "").lower()
        limit = args.get("max_results", 5)
        if not query or len(query) > 256 or type(limit) is not int or not 1 <= limit <= 8:
            raise ValueError("Invalid fixture search")
        anchor = re.match(r"order (?:#)?([0-9]+) (return accepted|refund followup)(?: (.*))?$", query)
        ids = []
        if anchor and anchor[1] == "1042":
            ids = ["mail-return-1042"] if anchor[2] == "return accepted" else list(MESSAGES)
            if anchor[3] != "matching bank credit":
                ids = [ref for ref in ids if ref != "mail-credit-matching"]
            if anchor[3]:
                ids = [ref for ref in ids if anchor[3] in (MESSAGES[ref]["subject"] + " " + MESSAGES[ref]["body"]).lower()]
        return {"messages": [{"message_id": ref} for ref in ids[:limit]], "source_mode": "fixture_demo", "simulated": True}
    if name == "get_email_details":
        ref = args.get("message_id")
        if ref not in MESSAGES:
            raise ValueError("Unknown fixture message")
        message = MESSAGES[ref]
        return {"message_id": ref, **message, "from": "alerts@" + message["sender_domain"],
                "authentication_results": {}, "source_mode": "fixture_demo", "simulated": True}
    if name=="search_return_email":return {"found":True,"email":RETURN,"simulated":True}
    if name=="check_refund_update":
        scenario=args.get("scenario","none")
        emails={
         "none":None,
         "wrong_order":{"id":"mail-other","order_id":"9999","amount":2499,"status":"issued"},
         "wrong_amount":{"id":"mail-amount","order_id":"1042","amount":1499,"status":"issued"},
         "matching_issued":{"id":"mail-1042-issued","order_id":"1042","amount":2499,"status":"issued"}
        }
        if scenario not in emails: raise ValueError("Invalid scenario")
        return {"email":emails[scenario],"scenario":scenario,"simulated":True}
    raise ValueError("Tool not found")
def respond(msg):
    method=msg.get("method"); id=msg.get("id")
    if id is None:return
    try:
        if method=="initialize":
            result={"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"gmail-fixture","version":"0.1"}}
        elif method=="tools/list":
            result={"tools":[{"name":k,**v} for k,v in TOOLS.items()]}
        elif method=="tools/call":
            p=msg.get("params",{})
            value=execute(p.get("name"),p.get("arguments",{}))
            result={"content":[{"type":"text","text":json.dumps(value)}]}
        else:raise ValueError("Unknown method")
        print(json.dumps({"jsonrpc":"2.0","id":id,"result":result}),flush=True)
    except Exception as e:
        print(json.dumps({"jsonrpc":"2.0","id":id,"error":{"code":-32000,"message":str(e)}}),flush=True)
for line in sys.stdin:
    try:respond(json.loads(line))
    except Exception:pass
