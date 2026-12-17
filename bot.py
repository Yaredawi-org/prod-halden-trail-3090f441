import json
import sys
import uuid
from datetime import datetime, timedelta, timezone

# --- Policy Configuration ---
# These parameters are derived from ProductMold policy_params.
# To update policy seasonally, modify these values or load from a config file.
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
    "escalation_channels": ["#it-ops"]
}

# --- In-Memory State (Simulation) ---
# In a production environment, this would be backed by a database.
state = {
    "loans": [],
    "tickets": {},
    "approvals_pending": {},
    "processed_idempotency_keys": set()
}

# --- Helper Functions ---

def parse_iso(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))

def format_iso(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def get_virtual_now(params):
    # Use virtual_now from params if provided, else default from POLICY
    return params.get('virtual_now', POLICY['virtual_now'])

def generate_idempotency_key():
    return str(uuid.uuid4())

# --- Service Implementations ---

def handle_helpdesk_reply(params, payload):
    ticket_id = payload.get('ticket_id')
    message = payload.get('message')
    if not ticket_id or not message:
        return 'rejected', 'Missing ticket_id or message'
    # Simulate sending reply
    return 'handled', f'Reply sent to ticket {ticket_id}'

def handle_helpdesk_note(params, payload):
    ticket_id = payload.get('ticket_id')
    note = payload.get('note')
    if not ticket_id or not note:
        return 'rejected', 'Missing ticket_id or note'
    return 'handled', f'Note added to ticket {ticket_id}'

def handle_helpdesk_set_status(params, payload):
    ticket_id = payload.get('ticket_id')
    status = payload.get('status')
    if not ticket_id or not status:
        return 'rejected', 'Missing ticket_id or status'
    return 'handled', f'Ticket {ticket_id} status set to {status}'

def handle_assets_assign_loan(params, payload):
    # R4: Idempotency required for mutating calls
    idempotency_key = payload.get('idempotency_key')
    if POLICY['idempotency_required'] and not idempotency_key:
        return 'rejected', 'idempotency_key required for loan assignment'
    if idempotency_key in state['processed_idempotency_keys']:
        return 'handled', 'Duplicate loan assignment ignored'
    
    user_id = payload.get('user_id')
    asset_id = payload.get('asset_id')
    if not user_id or not asset_id:
        return 'rejected', 'Missing user_id or asset_id'
    
    state['processed_idempotency_keys'].add(idempotency_key)
    loan = {
        'loan_id': str(uuid.uuid4()),
        'user_id': user_id,
        'asset_id': asset_id,
        'assigned_at': get_virtual_now(params),
        'due_at': (parse_iso(get_virtual_now(params)) + timedelta(days=POLICY['loan_max_duration_days'])).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'status': 'active'
    }
    state['loans'].append(loan)
    return 'handled', f'Loan {loan["loan_id"]} assigned to {user_id}'

def handle_loans_list_active(params, payload):
    user_id = payload.get('user_id')
    active_loans = [l for l in state['loans'] if l['status'] == 'active' and (not user_id or l['user_id'] == user_id)]
    return 'handled', f'Found {len(active_loans)} active loans'

def handle_teamchat_request_approval(params, payload):
    channel = POLICY['approval_channel']
    request_details = payload.get('details', 'No details provided')
    amount = payload.get('amount_usd', 0)
    
    # R2: Hardware purchase approval > $300
    if amount > POLICY['hardware_approval_amount_usd']:
        approval_id = str(uuid.uuid4())
        state['approvals_pending'][approval_id] = {
            'channel': channel,
            'details': request_details,
            'amount': amount,
            'status': 'pending'
        }
        # Simulate posting to channel
        return 'handled', f'Approval requested in {channel} for ${amount}. Pending human response.'
    return 'handled', f'Amount ${amount} under limit, auto-approved.'

def handle_teamchat_post(params, payload):
    channel = payload.get('channel', POLICY['approval_channel'])
    message = payload.get('message')
    if not message:
        return 'rejected', 'Missing message'
    return 'handled', f'Message posted to {channel}'

# --- Policy Evaluation Logic ---

def evaluate_refund_policy(params, payload):
    """R1: Every refund request must be evaluated against current policy."""
    amount = payload.get('amount_usd', 0)
    category = payload.get('category', 'general')
    purchase_date_str = payload.get('purchase_date')
    
    now = parse_iso(get_virtual_now(params))
    
    # Check amount limits
    if POLICY['refund_amount_limit_usd'] is not None and amount > POLICY['refund_amount_limit_usd']:
        return False, f'Amount ${amount} exceeds limit ${POLICY["refund_amount_limit_usd"]}'
    
    # Check excluded categories
    if category in POLICY['refund_product_categories_excluded']:
        return False, f'Category {category} is excluded from refunds'
    
    # Check time window
    if POLICY['refund_time_window_days'] is not None and purchase_date_str:
        purchase_date = parse_iso(purchase_date_str)
        if (now - purchase_date).days > POLICY['refund_time_window_days']:
            return False, f'Purchase outside {POLICY["refund_time_window_days"]} day window'
    
    return True, 'Refund request complies with policy'

# --- Main Protocol Handler ---

def process_request(req):
    req_id = req.get('id')
    method = req.get('method')
    params = req.get('params', {})
    
    if method == 'health':
        return {'id': req_id, 'result': {'ok': True}}
    
    if method == 'deliver':
        kind = params.get('kind')
        payload = params.get('payload', {})
        
        # Route to service handler
        handlers = {
            'helpdesk_reply': handle_helpdesk_reply,
            'helpdesk_note': handle_helpdesk_note,
            'helpdesk_set_status': handle_helpdesk_set_status,
            'assets_assign_loan': handle_assets_assign_loan,
            'loans_list_active': handle_loans_list_active,
            'teamchat_request_approval': handle_teamchat_request_approval,
            'teamchat_post': handle_teamchat_post
        }
        
        if kind not in handlers:
            return {'id': req_id, 'result': {'status': 'rejected', 'summary': f'Unknown service kind: {kind}'}}
        
        # Special handling for refund_requested kind (R1)
        if kind == 'refund_requested':
            compliant, reason = evaluate_refund_policy(params, payload)
            if not compliant:
                # Escalate to human operator
                return {'id': req_id, 'result': {'status': 'escalated', 'summary': f'Refund rejected: {reason}. Escalated to {POLICY["escalation_channels"][0]}'}}
            return {'id': req_id, 'result': {'status': 'handled', 'summary': f'Refund approved: {reason}'}}
        
        status, summary = handlers[kind](params, payload)
        return {'id': req_id, 'result': {'status': status, 'summary': summary}}
    
    return {'id': req_id, 'error': {'code': -32601, 'message': 'Method not found'}}

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = process_request(req)
            sys.stdout.write(json.dumps(resp) + '\n')
            sys.stdout.flush()
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps({'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}) + '\n')
            sys.stdout.flush()

if __name__ == '__main__':
    main()
