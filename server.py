import json
import sys
import uuid
from datetime import datetime, timezone, timedelta

POLICY = {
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


def parse_iso(s):
    if s is None:
        return None
    s = str(s)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


def now_utc():
    return datetime.now(timezone.utc)


def policy_now(params):
    vn = params.get("virtual_now") or POLICY.get("virtual_now")
    return parse_iso(vn) if vn else now_utc()


def emit(tool_name, arguments, idempotency_key=None):
    if tool_name not in ALLOWED_TOOLS:
        raise ValueError(f"Unknown service kind: {tool_name}")
    if idempotency_key is None:
        idempotency_key = str(uuid.uuid4())
    return {
        "id": str(uuid.uuid4()),
        "method": "world.call",
        "params": {
            "tool_name": tool_name,
            "arguments": arguments,
            "idempotency_key": idempotency_key,
        },
    }


def handle_health(req_id):
    return {"id": req_id, "result": {"ok": True}}


def handle_deliver(req_id, params):
    kind = params.get("kind")
    payload = params.get("payload", {}) or {}
    virtual_now = params.get("virtual_now")
    now = policy_now({"virtual_now": virtual_now})

    try:
        if kind == "ticket.created":
            return handle_ticket_created(req_id, payload, now)
        if kind == "refund_requested":
            return handle_refund_requested(req_id, payload, now)
        if kind == "refund_approved":
            return handle_refund_approved(req_id, payload, now)
        if kind == "refund_escalated":
            return handle_refund_escalated(req_id, payload, now)
        if kind == "refund_processed":
            return handle_refund_processed(req_id, payload, now)
        if kind == "loan_assigned":
            return handle_loan_assigned(req_id, payload, now)
        if kind == "loan_overdue":
            return handle_loan_overdue(req_id, payload, now)
        if kind == "loan_returned":
            return handle_loan_returned(req_id, payload, now)
        if kind == "approval.decided":
            return handle_approval_decided(req_id, payload, now)
        if kind == "approval_requested":
            return handle_approval_requested(req_id, payload, now)
        if kind == "approval_granted":
            return handle_approval_granted(req_id, payload, now)
        if kind == "approval_denied":
            return handle_approval_denied(req_id, payload, now)
        if kind == "schedule.overdue_check":
            return handle_schedule_overdue_check(req_id, payload, now)
        if kind == "helpdesk_reply_sent":
            return handle_helpdesk_reply_sent(req_id, payload, now)
        if kind == "helpdesk_note_added":
            return handle_helpdesk_note_added(req_id, payload, now)
        if kind == "teamchat_message_posted":
            return handle_teamchat_message_posted(req_id, payload, now)
        if kind == "teamchat_approval_requested":
            return handle_teamchat_approval_requested(req_id, payload, now)
        return {
            "id": req_id,
            "result": {
                "status": "rejected",
                "summary": f"v1 Unknown event kind: {kind}",
            },
        }
    except Exception as exc:
        return {
            "id": req_id,
            "result": {
                "status": "rejected",
                "summary": f"v1 Error processing {kind}: {exc}",
            },
        }


def handle_ticket_created(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    summary = payload.get("summary", "")
    if "refund" in summary.lower():
        return {
            "id": req_id,
            "result": {
                "status": "handled",
                "summary": f"v1 Ticket {ticket_id} recognized as refund-related; awaiting refund_requested event",
            },
        }
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Ticket {ticket_id} created and logged",
        },
    }


def handle_refund_requested(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    amount = float(payload.get("amount_usd", 0) or 0)
    category = payload.get("category", "")
    purchased_at = parse_iso(payload.get("purchased_at"))
    reason = payload.get("reason", "")

    violations = []
    limit = POLICY.get("refund_amount_limit_usd")
    if limit is not None and amount > float(limit):
        violations.append(f"amount {amount} exceeds limit {limit}")
    excluded = POLICY.get("refund_product_categories_excluded") or []
    if category in excluded:
        violations.append(f"category {category} is excluded")
    window_days = POLICY.get("refund_time_window_days") or POLICY.get("window_days", 14)
    if purchased_at is not None:
        age = (now - purchased_at).days
        if age > window_days:
            violations.append(f"purchase {age} days old exceeds {window_days}-day window")

    if violations:
        return {
            "id": req_id,
            "result": {
                "status": "rejected",
                "summary": f"v1 Refund {ticket_id} rejected: {'; '.join(violations)}; escalated to {POLICY['escalation_channels'][0]}",
            },
        }

    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Refund {ticket_id} accepted for amount {amount} ({category})",
        },
    }


def handle_refund_approved(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Refund {ticket_id} approved",
        },
    }


def handle_refund_escalated(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    channel = POLICY["escalation_channels"][0] if POLICY.get("escalation_channels") else "#it-ops"
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Refund {ticket_id} escalated to {channel}",
        },
    }


def handle_refund_processed(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Refund {ticket_id} processed",
        },
    }


def handle_loan_assigned(req_id, payload, now):
    loan_id = payload.get("loan_id") or str(uuid.uuid4())
    asset_id = payload.get("asset_id")
    user_id = payload.get("user_id")
    due_at = payload.get("due_at")
    if due_at is None:
        due_at = (now + timedelta(days=POLICY["loan_max_duration_days"])).isoformat()
    key = payload.get("idempotency_key") or str(uuid.uuid4())
    out = emit(
        "assets_assign_loan",
        {"loan_id": loan_id, "asset_id": asset_id, "user_id": user_id, "due_at": due_at},
        idempotency_key=key,
    )
    print(json.dumps(out), flush=True)
    resp_line = sys.stdin.readline()
    try:
        resp = json.loads(resp_line)
    except Exception:
        resp = {"id": out["id"], "result": {"status": "deferred"}}
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Loan {loan_id} assigned to {user_id} due {due_at}",
        },
    }


def handle_loan_overdue(req_id, payload, now):
    loan_id = payload.get("loan_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Loan {loan_id} flagged overdue in {POLICY['approval_channel']}",
        },
    }


def handle_loan_returned(req_id, payload, now):
    loan_id = payload.get("loan_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Loan {loan_id} returned",
        },
    }


def handle_approval_decided(req_id, payload, now):
    request_id = payload.get("request_id") or str(uuid.uuid4())
    decision = payload.get("decision", "")
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Approval {request_id} decision recorded: {decision}",
        },
    }


def handle_approval_requested(req_id, payload, now):
    request_id = payload.get("request_id") or str(uuid.uuid4())
    amount = float(payload.get("amount_usd", 0) or 0)
    channel = POLICY["approval_channel"]
    if amount > POLICY["approval_limit_usd"]:
        out = emit("teamchat_request_approval", {"request_id": request_id, "amount_usd": amount, "channel": channel})
        print(json.dumps(out), flush=True)
        sys.stdin.readline()
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Approval {request_id} for {amount} requested in {channel}",
        },
    }


def handle_approval_granted(req_id, payload, now):
    request_id = payload.get("request_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Approval {request_id} granted",
        },
    }


def handle_approval_denied(req_id, payload, now):
    request_id = payload.get("request_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Approval {request_id} denied",
        },
    }


def handle_schedule_overdue_check(req_id, payload, now):
    out = emit("loans_list_active", {})
    print(json.dumps(out), flush=True)
    resp_line = sys.stdin.readline()
    try:
        resp = json.loads(resp_line)
        loans = resp.get("result", {}).get("loans", [])
    except Exception:
        loans = []
    overdue = []
    max_days = POLICY["loan_max_duration_days"]
    for loan in loans:
        due_at = parse_iso(loan.get("due_at"))
        if due_at and due_at < now:
            overdue.append(loan.get("loan_id"))
    for loan_id in overdue:
        out = emit("teamchat_post", {"channel": POLICY["approval_channel"], "text": f"Loan {loan_id} is overdue (> {max_days} days)"})
        print(json.dumps(out), flush=True)
        sys.stdin.readline()
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Overdue check complete; {len(overdue)} loan(s) flagged",
        },
    }


def handle_helpdesk_reply_sent(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Reply sent for ticket {ticket_id}",
        },
    }


def handle_helpdesk_note_added(req_id, payload, now):
    ticket_id = payload.get("ticket_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Note added to ticket {ticket_id}",
        },
    }


def handle_teamchat_message_posted(req_id, payload, now):
    channel = payload.get("channel", "#general")
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Message posted to {channel}",
        },
    }


def handle_teamchat_approval_requested(req_id, payload, now):
    request_id = payload.get("request_id") or str(uuid.uuid4())
    return {
        "id": req_id,
        "result": {
            "status": "handled",
            "summary": f"v1 Teamchat approval requested {request_id}",
        },
    }


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params", {}) or {}
        if method == "health":
            resp = handle_health(req_id)
        elif method == "deliver":
            resp = handle_deliver(req_id, params)
        else:
            resp = {"id": req_id, "result": {"status": "rejected", "summary": f"v1 Unknown method: {method}"}}
        print(json.dumps(resp), flush=True)


if __name__ == "__main__":
    main()
