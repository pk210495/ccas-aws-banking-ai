"""
CCAS-AWS Banking AI — Action Group Lambda Handler
Handles all Bedrock Agent action group invocations for banking operations.
Routes to: AccountServices, CardServices, TransactionServices, LoanServices, Authentication
"""

import json
import logging
import hmac
import os
import random
import secrets
import string
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb')
sns = boto3.client('sns')

CUSTOMER_TABLE = os.environ.get('CUSTOMER_TABLE', 'ccas-banking-customers')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')

customer_table = dynamodb.Table(CUSTOMER_TABLE)
session_table = dynamodb.Table(SESSION_TABLE)


# ─── Mock Data Layer ──────────────────────────────────────────────────────────
# In production, replace these with real core banking system API calls

MOCK_CUSTOMERS = {
    'CUST001': {
        'customerId': 'CUST001',
        'name': 'Alice Johnson',
        'mobile': '+1-555-0101',
        'email': 'alice.johnson@email.com',
        'dateOfBirth': '1985-03-15',
        'last4SSN': '4321',
        'accounts': {
            'checking': {'accountId': 'CHK001', 'balance': 3450.72, 'status': 'active'},
            'savings': {'accountId': 'SAV001', 'balance': 12890.50, 'status': 'active'},
            'credit': {'accountId': 'CRD001', 'balance': -850.25, 'limit': 5000, 'status': 'active'},
        },
        'cards': {
            'debit': {'cardId': 'DBT001', 'last4': '4523', 'status': 'active', 'limit': 2000},
            'credit': {'cardId': 'CRD001', 'last4': '7891', 'status': 'active', 'limit': 5000},
        },
        'loans': [],
        'verified': False,
    },
    'CUST002': {
        'customerId': 'CUST002',
        'name': 'Bob Smith',
        'mobile': '+1-555-0202',
        'email': 'bob.smith@email.com',
        'dateOfBirth': '1979-11-22',
        'last4SSN': '8765',
        'accounts': {
            'checking': {'accountId': 'CHK002', 'balance': 7230.15, 'status': 'active'},
            'savings': {'accountId': 'SAV002', 'balance': 45000.00, 'status': 'active'},
        },
        'cards': {
            'debit': {'cardId': 'DBT002', 'last4': '3312', 'status': 'active', 'limit': 3000},
        },
        'loans': [
            {
                'loanId': 'LOAN001',
                'type': 'home',
                'amount': 280000,
                'balance': 245800,
                'rate': 6.75,
                'emi': 1890,
                'nextDue': '2026-04-01',
                'status': 'active',
            }
        ],
        'verified': False,
    },
}

LOAN_RATES = {
    'personal': {'min': 10.99, 'max': 18.99, 'term': '12-60 months'},
    'home': {'min': 6.25, 'max': 7.75, 'term': '15-30 years'},
    'auto': {'min': 5.99, 'max': 11.99, 'term': '24-84 months'},
    'student': {'min': 4.99, 'max': 8.99, 'term': '5-20 years'},
    'business': {'min': 8.50, 'max': 16.50, 'term': '12-84 months'},
}

MOCK_TRANSACTIONS = {
    'CHK001': [
        {'id': 'TXN001', 'date': '2026-03-18', 'description': 'Amazon.com', 'amount': -45.99, 'type': 'debit'},
        {'id': 'TXN002', 'date': '2026-03-17', 'description': 'Whole Foods', 'amount': -127.50, 'type': 'debit'},
        {'id': 'TXN003', 'date': '2026-03-15', 'description': 'Direct Deposit - Payroll', 'amount': 3200.00, 'type': 'credit'},
        {'id': 'TXN004', 'date': '2026-03-14', 'description': 'Netflix', 'amount': -15.99, 'type': 'debit'},
        {'id': 'TXN005', 'date': '2026-03-12', 'description': 'Uber', 'amount': -28.50, 'type': 'debit'},
        {'id': 'TXN006', 'date': '2026-03-10', 'description': 'Shell Gas Station', 'amount': -62.30, 'type': 'debit'},
        {'id': 'TXN007', 'date': '2026-03-08', 'description': 'Starbucks', 'amount': -7.45, 'type': 'debit'},
        {'id': 'TXN008', 'date': '2026-03-05', 'description': 'ATM Withdrawal', 'amount': -200.00, 'type': 'debit'},
        {'id': 'TXN009', 'date': '2026-03-03', 'description': 'Venmo Transfer from John', 'amount': 50.00, 'type': 'credit'},
        {'id': 'TXN010', 'date': '2026-03-01', 'description': 'Electric Bill', 'amount': -89.22, 'type': 'debit'},
    ],
}

OTP_STORE = {}  # In-memory OTP store (use DynamoDB/Redis in production)
MAX_OTP_ATTEMPTS = 3


# ─── Handler Router ───────────────────────────────────────────────────────────

def handler(event, context):
    """Main router for Bedrock Agent action group invocations."""
    logger.info(f"Action group event: {json.dumps(event, default=str)}")

    api_path = event.get('apiPath', '')
    parameters = _extract_parameters(event)
    session_attributes = event.get('sessionAttributes', {})
    customer_id = session_attributes.get('customerId', parameters.get('customerId', ''))

    logger.info(f"API path: {api_path}, customerId: {customer_id}")

    route_map = {
        # Account Services
        '/get_account_balance': get_account_balance,
        '/get_account_details': get_account_details,
        '/get_mini_statement': get_mini_statement,
        # Card Services
        '/lock_card': lock_card,
        '/unlock_card': unlock_card,
        '/report_lost_stolen': report_lost_stolen,
        '/request_card_replacement': request_card_replacement,
        # Transaction Services
        '/get_transaction_history': get_transaction_history,
        '/initiate_transfer': initiate_transfer,
        '/dispute_transaction': dispute_transaction,
        # Loan Services
        '/get_loan_rates': get_loan_rates,
        '/check_loan_eligibility': check_loan_eligibility,
        '/get_loan_status': get_loan_status,
        # Authentication
        '/verify_customer': verify_customer,
        '/send_otp': send_otp,
        '/verify_otp': verify_otp,
    }

    handler_fn = route_map.get(api_path)
    if not handler_fn:
        return _response(event, 400, {'error': f'Unknown API path: {api_path}'})

    try:
        result = handler_fn(customer_id, parameters, session_attributes)
        return _response(event, 200, result)
    except Exception as e:
        logger.error(f"Error in {api_path}: {str(e)}", exc_info=True)
        return _response(event, 500, {'error': 'Internal error. Please try again.'})


# ─── Account Services ─────────────────────────────────────────────────────────

def get_account_balance(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found. Please verify your identity first.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity before accessing account information.'}

    account_type = params.get('accountType', '').lower()
    accounts = customer.get('accounts', {})

    if account_type and account_type in accounts:
        account = accounts[account_type]
        balance = account['balance']
        if account_type == 'credit':
            available = account['limit'] + balance  # balance is negative
            return {
                'accountType': account_type,
                'accountId': account['accountId'],
                'currentBalance': abs(balance),
                'availableCredit': available,
                'creditLimit': account['limit'],
                'status': account['status'],
                'message': f'Your {account_type} account balance is ${abs(balance):,.2f}. '
                           f'Available credit: ${available:,.2f} of ${account["limit"]:,.2f} limit.',
            }
        return {
            'accountType': account_type,
            'accountId': account['accountId'],
            'balance': balance,
            'status': account['status'],
            'message': f'Your {account_type} account balance is ${balance:,.2f}.',
        }

    # Return all accounts
    summary = []
    for acc_type, acc in accounts.items():
        if acc_type == 'credit':
            summary.append(f"{acc_type}: ${abs(acc['balance']):,.2f} owed (limit ${acc['limit']:,.2f})")
        else:
            summary.append(f"{acc_type}: ${acc['balance']:,.2f}")

    return {
        'accounts': {
            acc_type: {'balance': acc['balance'], 'status': acc['status']}
            for acc_type, acc in accounts.items()
        },
        'message': 'Account balances: ' + ', '.join(summary),
    }


def get_account_details(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    account_type = params.get('accountType', '').lower()
    account = customer['accounts'].get(account_type)
    if not account:
        return {'error': f'No {account_type} account found for your profile.'}

    return {
        'accountType': account_type,
        'accountId': account['accountId'],
        'balance': account['balance'],
        'status': account['status'],
        'customerName': customer['name'],
        'message': f'{account_type.capitalize()} account {account["accountId"]} — '
                   f'Balance: ${account["balance"]:,.2f}, Status: {account["status"]}',
    }


def get_mini_statement(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    account_type = params.get('accountType', 'checking').lower()
    count = int(params.get('count', 5))
    account = customer['accounts'].get(account_type, {})
    account_id = account.get('accountId', '')

    transactions = MOCK_TRANSACTIONS.get(account_id, [])[:count]

    if not transactions:
        return {'message': f'No recent transactions found for your {account_type} account.'}

    txn_lines = []
    for txn in transactions:
        sign = '+' if txn['amount'] > 0 else ''
        txn_lines.append(
            f"{txn['date']}: {txn['description']} — {sign}${txn['amount']:,.2f}"
        )

    return {
        'accountType': account_type,
        'transactions': transactions,
        'count': len(transactions),
        'message': f'Last {len(transactions)} transactions on your {account_type} account:\n' +
                   '\n'.join(txn_lines),
    }


# ─── Card Services ────────────────────────────────────────────────────────────

def lock_card(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    card_type = params.get('cardType', '').lower()
    card = customer['cards'].get(card_type)
    if not card:
        return {'error': f'No {card_type} card found on your account.'}

    if card['status'] == 'locked':
        return {'message': f'Your {card_type} card ending in {card["last4"]} is already locked.'}

    # In production: call card management API
    card['status'] = 'locked'
    return {
        'cardType': card_type,
        'last4': card['last4'],
        'status': 'locked',
        'message': f'Your {card_type} card ending in {card["last4"]} has been locked successfully. '
                   f'You can unlock it anytime through this assistant.',
    }


def unlock_card(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}

    otp_verified = session_attrs.get('otpVerified', 'false')
    if otp_verified != 'true':
        return {'requiresOTP': True, 'message': 'For your security, please verify with OTP before unlocking your card.'}

    card_type = params.get('cardType', '').lower()
    card = customer['cards'].get(card_type)
    if not card:
        return {'error': f'No {card_type} card found.'}

    card['status'] = 'active'
    return {
        'cardType': card_type,
        'last4': card['last4'],
        'status': 'active',
        'message': f'Your {card_type} card ending in {card["last4"]} has been unlocked.',
    }


def report_lost_stolen(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    card_type = params.get('cardType', '').lower()
    reason = params.get('reason', 'lost').lower()
    card = customer['cards'].get(card_type)
    if not card:
        return {'error': f'No {card_type} card found.'}

    card['status'] = 'blocked'
    ref_number = 'REF' + ''.join(random.choices(string.digits, k=8))

    return {
        'cardType': card_type,
        'last4': card['last4'],
        'status': 'blocked',
        'reason': reason,
        'referenceNumber': ref_number,
        'replacementETA': '5-7 business days',
        'message': f'Your {card_type} card ending in {card["last4"]} has been blocked due to being reported {reason}. '
                   f'Reference number: {ref_number}. A replacement card will be mailed within 5-7 business days.',
    }


def request_card_replacement(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    card_type = params.get('cardType', '').lower()
    reason = params.get('reason', 'damaged')
    card = customer['cards'].get(card_type)
    if not card:
        return {'error': f'No {card_type} card found.'}

    ref_number = 'REPL' + ''.join(random.choices(string.digits, k=7))
    return {
        'cardType': card_type,
        'referenceNumber': ref_number,
        'eta': '5-7 business days',
        'message': f'Replacement {card_type} card requested successfully. '
                   f'Reason: {reason}. Reference: {ref_number}. '
                   f'Expected delivery: 5-7 business days to your address on file.',
    }


# ─── Transaction Services ─────────────────────────────────────────────────────

def get_transaction_history(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    account_type = params.get('accountType', 'checking').lower()
    count = int(params.get('count', 10))
    account = customer['accounts'].get(account_type, {})
    account_id = account.get('accountId', '')

    transactions = MOCK_TRANSACTIONS.get(account_id, [])[:count]

    if not transactions:
        return {'message': f'No transactions found for your {account_type} account.'}

    lines = []
    for txn in transactions:
        sign = '+' if txn['amount'] > 0 else ''
        lines.append(f"{txn['date']}: {txn['description']} ({sign}${txn['amount']:,.2f})")

    return {
        'accountType': account_type,
        'transactions': transactions,
        'total': len(transactions),
        'message': f'Here are your last {len(transactions)} {account_type} transactions:\n' +
                   '\n'.join(lines),
    }


def initiate_transfer(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    amount = float(params.get('amount', 0))
    from_type = params.get('fromAccountType', '').lower()
    to_type = params.get('toAccountType', '').lower()
    memo = params.get('memo', '')

    if amount <= 0:
        return {'error': 'Transfer amount must be greater than zero.'}

    if amount > 500 and session_attrs.get('otpVerified') != 'true':
        return {
            'requiresOTP': True,
            'amount': amount,
            'message': f'For transfers over $500, we require OTP verification. '
                       f'An OTP has been sent to your registered mobile number. '
                       f'Please provide the OTP to proceed with the ${amount:,.2f} transfer.',
        }

    from_account = customer['accounts'].get(from_type)
    to_account = customer['accounts'].get(to_type)

    if not from_account:
        return {'error': f'No {from_type} account found.'}
    if not to_account:
        return {'error': f'No {to_type} account found.'}
    if from_account['balance'] < amount:
        return {'error': f'Insufficient funds. Your {from_type} balance is ${from_account["balance"]:,.2f}.'}

    # Perform transfer (in production: call core banking API)
    from_account['balance'] -= amount
    to_account['balance'] += amount

    ref_number = 'TRF' + ''.join(random.choices(string.digits, k=9))
    timestamp = datetime.now(timezone.utc).isoformat()

    return {
        'referenceNumber': ref_number,
        'fromAccount': from_type,
        'toAccount': to_type,
        'amount': amount,
        'timestamp': timestamp,
        'newFromBalance': from_account['balance'],
        'newToBalance': to_account['balance'],
        'memo': memo,
        'message': f'Transfer of ${amount:,.2f} from your {from_type} to {to_type} account completed. '
                   f'Reference: {ref_number}. New {from_type} balance: ${from_account["balance"]:,.2f}.',
    }


def dispute_transaction(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    transaction_id = params.get('transactionId', '')
    reason = params.get('reason', '')

    if not transaction_id:
        return {'error': 'Please provide the transaction ID to dispute.'}

    dispute_ref = 'DSP' + ''.join(random.choices(string.digits, k=8))
    resolution_date = (datetime.now(timezone.utc) + timedelta(days=10)).strftime('%Y-%m-%d')

    return {
        'disputeReference': dispute_ref,
        'transactionId': transaction_id,
        'reason': reason,
        'status': 'filed',
        'resolutionDate': resolution_date,
        'message': f'Dispute filed for transaction {transaction_id}. '
                   f'Reference: {dispute_ref}. '
                   f'We will investigate and provide resolution by {resolution_date}. '
                   f'You may receive a provisional credit within 5 business days.',
    }


# ─── Loan Services ────────────────────────────────────────────────────────────

def get_loan_rates(customer_id, params, session_attrs):
    loan_type = params.get('loanType', '').lower()

    if loan_type and loan_type in LOAN_RATES:
        rate = LOAN_RATES[loan_type]
        return {
            'loanType': loan_type,
            'minRate': rate['min'],
            'maxRate': rate['max'],
            'term': rate['term'],
            'message': f'Current {loan_type} loan rates range from {rate["min"]}% to {rate["max"]}% APR, '
                       f'with terms of {rate["term"]}. Rates depend on credit score and income.',
        }

    # Return all rates
    rates_lines = [
        f'{lt.capitalize()}: {r["min"]}%-{r["max"]}% APR ({r["term"]})'
        for lt, r in LOAN_RATES.items()
    ]
    return {
        'rates': LOAN_RATES,
        'message': 'Current SecureBank loan rates:\n' + '\n'.join(rates_lines),
    }


def check_loan_eligibility(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    loan_type = params.get('loanType', 'personal').lower()
    requested_amount = float(params.get('requestedAmount', 0))
    term_months = int(params.get('termMonths', 60))

    if requested_amount <= 0:
        return {'error': 'Please specify the loan amount.'}

    # Simplified eligibility check (in production: call credit bureau / underwriting)
    max_loan = {
        'personal': 50000,
        'home': 1000000,
        'auto': 75000,
        'student': 100000,
        'business': 250000,
    }

    eligible = requested_amount <= max_loan.get(loan_type, 25000)
    rate = LOAN_RATES.get(loan_type, {})
    rate_offered = rate.get('min', 10.99) + 1.5  # Simplified

    if eligible:
        monthly_rate = rate_offered / 100 / 12
        emi = (requested_amount * monthly_rate * (1 + monthly_rate) ** term_months) / \
              ((1 + monthly_rate) ** term_months - 1)

        return {
            'eligible': True,
            'loanType': loan_type,
            'requestedAmount': requested_amount,
            'rateOffered': rate_offered,
            'termMonths': term_months,
            'estimatedEMI': round(emi, 2),
            'message': f'Congratulations! You are pre-qualified for a {loan_type} loan of ${requested_amount:,.2f} '
                       f'at {rate_offered}% APR for {term_months} months. '
                       f'Estimated monthly payment: ${emi:,.2f}. '
                       f'Would you like to proceed with the application?',
        }
    else:
        return {
            'eligible': False,
            'loanType': loan_type,
            'requestedAmount': requested_amount,
            'maxAvailable': max_loan.get(loan_type, 25000),
            'message': f'Based on your profile, you may qualify for up to ${max_loan.get(loan_type, 25000):,.2f} '
                       f'for a {loan_type} loan. Would you like to apply for a lower amount?',
        }


def get_loan_status(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}
    if not customer.get('verified'):
        return {'error': 'Please verify your identity first.'}

    loan_id = params.get('loanId', '')
    loans = customer.get('loans', [])

    if not loans:
        return {'message': 'You do not have any active loans with SecureBank.'}

    if loan_id:
        loan = next((l for l in loans if l['loanId'] == loan_id), None)
        if not loan:
            return {'error': f'Loan {loan_id} not found.'}
        loans = [loan]

    loan_lines = []
    for loan in loans:
        loan_lines.append(
            f"Loan {loan['loanId']} ({loan['type']}): "
            f"Balance ${loan['balance']:,.2f}, EMI ${loan['emi']}/month, "
            f"Next due: {loan['nextDue']}"
        )

    return {
        'loans': loans,
        'message': 'Your loan details:\n' + '\n'.join(loan_lines),
    }


# ─── Authentication ───────────────────────────────────────────────────────────

def verify_customer(customer_id, params, session_attrs):
    customer_id_param = params.get('customerId', customer_id)
    dob = params.get('dateOfBirth', '')
    last4_ssn = params.get('last4SSN', '')

    customer = MOCK_CUSTOMERS.get(customer_id_param)
    if not customer:
        # Try partial match by name or ID
        for cid, cdata in MOCK_CUSTOMERS.items():
            if cid == customer_id_param:
                customer = cdata
                break

    if not customer:
        return {
            'verified': False,
            'message': 'Customer not found. Please check your customer ID.',
        }

    dob_match = not dob or customer.get('dateOfBirth') == dob
    ssn_match = not last4_ssn or customer.get('last4SSN') == last4_ssn

    if dob_match or ssn_match:
        customer['verified'] = True
        return {
            'verified': True,
            'customerId': customer_id_param,
            'customerName': customer['name'],
            'sessionAttribute': {'customerId': customer_id_param, 'verified': 'true'},
            'message': f'Identity verified successfully. Welcome, {customer["name"]}! How can I help you today?',
        }

    return {
        'verified': False,
        'message': 'Verification failed. The information provided does not match our records. '
                   'Please try again or speak with a representative.',
    }


def send_otp(customer_id, params, session_attrs):
    customer = _get_customer(customer_id)
    if not customer:
        return {'error': 'Customer not found.'}

    otp = ''.join(secrets.choice(string.digits) for _ in range(6))
    OTP_STORE[customer_id] = {
        'otp': otp,
        'attempts': 0,
        'expires': (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    }

    mobile = customer.get('mobile', 'your registered number')
    masked_mobile = mobile[-4:] if len(mobile) >= 4 else mobile

    # In production: send the SMS via Amazon SNS or End User Messaging. Never log the code itself.
    logger.info("OTP issued for %s", customer_id)

    return {
        'sent': True,
        'maskedMobile': f'***-***-{masked_mobile}',
        'expiresInMinutes': 5,
        'message': f'A one-time password has been sent to your registered mobile ending in {masked_mobile}. '
                   f'Please enter the OTP to proceed. It expires in 5 minutes.',
    }


def verify_otp(customer_id, params, session_attrs):
    otp_input = params.get('otp', '')
    stored = OTP_STORE.get(customer_id)

    if not stored:
        return {
            'verified': False,
            'message': 'No OTP found. Please request a new OTP.',
        }

    expiry = datetime.fromisoformat(stored['expires'])
    if datetime.now(timezone.utc) > expiry:
        del OTP_STORE[customer_id]
        return {
            'verified': False,
            'message': 'OTP has expired. Please request a new one.',
        }

    stored['attempts'] = stored.get('attempts', 0) + 1
    if stored['attempts'] > MAX_OTP_ATTEMPTS:
        del OTP_STORE[customer_id]
        return {
            'verified': False,
            'message': 'Too many incorrect attempts. Please request a new OTP.',
        }

    if hmac.compare_digest(stored['otp'], str(otp_input)):
        del OTP_STORE[customer_id]
        return {
            'verified': True,
            'sessionAttribute': {'otpVerified': 'true'},
            'message': 'OTP verified successfully. You may now proceed.',
        }

    return {
        'verified': False,
        'message': 'Incorrect OTP. Please try again.',
    }


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _get_customer(customer_id):
    """Get customer from mock store (replace with DynamoDB in production)."""
    if not customer_id:
        return None
    return MOCK_CUSTOMERS.get(customer_id)


def _extract_parameters(event):
    """Extract parameters from Bedrock Agent event (handles both formats)."""
    params = {}

    # From requestBody
    request_body = event.get('requestBody', {})
    if request_body:
        content = request_body.get('content', {})
        json_content = content.get('application/json', {})
        properties = json_content.get('properties', [])
        for prop in properties:
            params[prop['name']] = prop['value']

    # From parameters list
    for param in event.get('parameters', []):
        params[param['name']] = param['value']

    return params


def _response(event, status_code, body):
    """Build Bedrock Agent action group response."""
    return {
        'messageVersion': '1.0',
        'response': {
            'actionGroup': event.get('actionGroup', ''),
            'apiPath': event.get('apiPath', ''),
            'httpMethod': event.get('httpMethod', 'POST'),
            'httpStatusCode': status_code,
            'responseBody': {
                'application/json': {
                    'body': json.dumps(body),
                },
            },
        },
        'sessionAttributes': event.get('sessionAttributes', {}),
        'promptSessionAttributes': event.get('promptSessionAttributes', {}),
    }
