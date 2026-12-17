import json
import sys
import uuid
from datetime import datetime, timezone, timedelta

VERSION = "v1"

POLICY_PARAMS = {
    "test_mode_only": True,
    "idempotency_required": True,
    "standard_window_days": 14,
    "window_days": 14,
    "late_window_days": 60,
    "defect_window_days": 365,
    "approval_limit_usd": 300.0,
    "fee_usd": 0.0,
    "label_fee_usd": 0.0,
    "incomplete_deduction_pct": 0.0,
    "deduction_pct": 0.0,
    "late_credit_bonus_pct": 0.0,
    "bonus_pct": 0.0,
    "max_history_count": 3,
    "approval_channel": "#it-ops",
    "reply_signature": "\u2014 Automated Refund Bot",
    "loan_max_duration_days": 14,
    "hardware_approval_amount_usd": 300,
    "use_idempotency_key": True,
    "schedule_overdue_check": "daily",
    "virtual_now": "2026-12-15T11:00:00Z",
    "refund_amount_limit_usd": None,
    "refund_product_categories_excluded": [],
    "refund_time_window_days": None,
    "escalation_channels": ["#it-ops"],
}

ALLOWED_TOOLS = [
    "helpdesk_reply",
    "helpdesk_note",
    "helpdesk_set_status",
    "assets_assign_loan",
    "loans_list_active",
    "teamchat_request_approval",
    "teamchat_post",
]

MUTATING_TOOLS = {
    "helpdesk_reply",
    "helpdesk_note",
    "helpdesk_set_status",
    "assets_assign_loan",
    "teamchat_request_approval",
    "teamchat_post",
}


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def now_utc():
    return datetime.now(timezone.utc)


def get_virtual_now(params):
    vn = params.get("virtual_now") or POLICY_PARAMS.get("virtual_now")
    dt = parse_iso(vn)
    if dt is None:
        dt = now_utc()
    return dt


def make_idempotency_key(kind, payload):
    base = f"{kind}:{json.dumps(payload, sort_keys=True)}"
    return f"refund-bot-{uuid.uuid5(uuid.NAMESPACE_URL, base)}"


def call_world(tool_name, arguments, idempotency_key=None):
    if tool_name not in ALLOWED_TOOLS:
        return None
    if tool_name in MUTATING_TOOLS and POLICY_PARAMS["idempotency_required"]:
        if idempotency_key is None:
            idempotency_key = make_idempotency_key(tool_name, arguments)
        arguments = dict(arguments)
        arguments["idempotency_key"] = idempotency_key
    msg = {"id": str(uuid.uuid4()), "method": "world.call", "params": {"tool_name": tool_name, "arguments": arguments, "idempotency_key": idempotency_key or make_idempotency_key(tool_name, arguments)}}
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()
    line = sys.stdin.readline()
    if not line:
        return None
    try:
        return json.loads(line)
    except Exception:
        return None


def evaluate_refund(payload):
    amount = float(payload.get("amount", 0) or 0)
    category = payload.get("category", "")
    requested_at = parse_iso(payload.get("requested_at", ""))
    virtual_now = get_virtual_now(payload)
    limit = POLICY_PARAMS.get("refund_amount_limit_usd")
    if limit is not None and amount > float(limit):
        return False, f"amount {amount} exceeds limit {limit}"
    excluded = POLICY_PARAMS.get("refund_product_categories_excluded") or []
    if category in excluded:
        return False, f"category {category} is excluded"
    window_days = POLICY_PARAMS.get("refund_time_window_days") or POLICY_PARAMS.get("window_days")
    if window_days is not None and requested_at is not None:
        if virtual_now - requested_at > timedelta(days=int(window_days)):
            return False, f"request older than {window_days} days"
    return True, "ok"


def handle_refund_requested(req_id, payload):
    ticket_id = payload.get("ticket_id", "unknown")
    amount = float(payload.get("amount", 0) or 0)
    ok, reason = evaluate_refund(payload)
    if not ok:
        call_world("helpdesk_set_status", {"ticket_id": ticket_id, "status": "escalated"}, idempotency_key=make_idempotency_key("helpdesk_set_status", {"ticket_id": ticket_id, "status": "escalated"}))
        call_world("teamchat_post", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Refund escalated for {ticket_id}: {reason}"}, idempotency_key=make_idempotency_key("teamchat_post", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Refund escalated for {ticket_id}: {reason}"}))
        call_world("helpdesk_reply", {"ticket_id": ticket_id, "text": f"Your refund request has been escalated for review: {reason}" + POLICY_PARAMS["reply_signature"]}, idempotency_key=make_idempotency_key("helpdesk_reply", {"ticket_id": ticket_id, "text": "escalated"}))
        return {"status": "deferred", "summary": f"v1 Refund {ticket_id} escalated: {reason}"}
    call_world("helpdesk_set_status", {"ticket_id": ticket_id, "status": "approved"}, idempotency_key=make_idempotency_key("helpdesk_set_status", {"ticket_id": ticket_id, "status": "approved"}))
    call_world("helpdesk_reply", {"ticket_id": ticket_id, "text": f"Refund of {amount} approved." + POLICY_PARAMS["reply_signature"]}, idempotency_key=make_idempotency_key("helpdesk_reply", {"ticket_id": ticket_id, "text": "approved"}))
    return {"status": "handled", "summary": f"v1 Refund {ticket_id} accepted for amount {amount} ()"}


def handle_loan_overdue_check(req_id, payload):
    virtual_now = get_virtual_now(payload)
    resp = call_world("loans_list_active", {}, idempotency_key=make_idempotency_key("loans_list_active", {}))
    flagged = 0
    if resp and isinstance(resp, dict) and resp.get("result"):
        loans = resp["result"].get("loans", [])
        for loan in loans:
            due = parse_iso(loan.get("due_at", ""))
            if due and virtual_now > due:
                call_world("teamchat_post", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Loan overdue: {loan.get('loan_id', 'unknown')}"}, idempotency_key=make_idempotency_key("teamchat_post", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Loan overdue: {loan.get('loan_id', 'unknown')}"}))
                flagged += 1
    return {"status": "handled", "summary": f"v1 Overdue check complete; {flagged} loan(s) flagged"}


def handle_assets_assign_loan(req_id, payload):
    loan_id = payload.get("loan_id", "unknown")
    amount = float(payload.get("amount", 0) or 0)
    if amount > POLICY_PARAMS["hardware_approval_amount_usd"]:
        call_world("teamchat_request_approval", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Hardware loan {loan_id} for {amount} requires approval"}, idempotency_key=make_idempotency_key("teamchat_request_approval", {"channel": POLICY_PARAMS["approval_channel"], "text": f"Hardware loan {loan_id} for {amount} requires approval"}))
        return {"status": "deferred", "summary": f"v1 Loan {loan_id} pending approval for amount {amount}"}
    call_world("assets_assign_loan", {"loan_id": loan_id, "amount": amount}, idempotency_key=make_idempotency_key("assets_assign_loan", {"loan_id": loan_id, "amount": amount}))
    return {"status": "handled", "summary": f"v1 Loan {loan_id} assigned for amount {amount}"}


def handle_deliver(req_id, params):
    kind = params.get("kind", "")
    payload = params.get("payload", {}) or {}
    if kind == "refund_requested":
        return handle_refund_requested(req_id, payload)
    if kind == "schedule.overdue_check":
        return handle_loan_overdue_check(req_id, payload)
    if kind == "assets_assign_loan":
        return handle_assets_assign_loan(req_id, payload)
    return {"status": "rejected", "summary": f"v1 Unknown event kind: {kind}"}


def handle_health(req_id, params):
    return {"ok": True}


def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params", {}) or {}
        if method == "health":
            result = handle_health(req_id, params)
            sys.stdout.write(json.dumps({"id": req_id, "result": result}) + "\n")
        elif method == "deliver":
            result = handle_deliver(req_id, params)
            sys.stdout.write(json.dumps({"id": req_id, "result": result}) + "\n")
        else:
            sys.stdout.write(json.dumps({"id": req_id, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
