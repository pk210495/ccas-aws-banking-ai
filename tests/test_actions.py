"""Unit tests for banking action groups (no AWS required)."""
import json
import sys
import os
from unittest.mock import MagicMock, patch

# Set dummy AWS env before importing banking_actions
os.environ.setdefault('AWS_DEFAULT_REGION', 'us-east-1')
os.environ.setdefault('AWS_ACCESS_KEY_ID', 'test')
os.environ.setdefault('AWS_SECRET_ACCESS_KEY', 'test')

# Patch boto3 resource/client before module-level initialization runs
with patch('boto3.resource', return_value=MagicMock()), \
     patch('boto3.client', return_value=MagicMock()):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../src/lambda/action-groups'))
    import banking_actions

# Replace DynamoDB tables with mocks (they're not needed for unit tests)
banking_actions.customer_table = MagicMock()
banking_actions.session_table = MagicMock()


def make_event(api_path, properties, session_attrs=None):
    return {
        'apiPath': api_path,
        'actionGroup': 'Test',
        'httpMethod': 'POST',
        'sessionAttributes': session_attrs or {},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [{'name': k, 'value': v} for k, v in properties.items()]
                }
            }
        }
    }


def get_body(result):
    return json.loads(result['response']['responseBody']['application/json']['body'])


def test_verify_customer():
    event = make_event('/verify_customer', {
        'customerId': 'CUST001',
        'dateOfBirth': '1985-03-15',
    })
    body = get_body(banking_actions.handler(event, None))
    assert body['verified'] is True, f"Expected verified=True, got {body}"
    print("  PASS: verify_customer")


def test_get_balance():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/get_account_balance',
                       {'customerId': 'CUST001', 'accountType': 'checking'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['balance'] == 3450.72, f"Got {body}"
    print("  PASS: get_account_balance (checking)")


def test_savings_balance():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/get_account_balance',
                       {'customerId': 'CUST001', 'accountType': 'savings'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['balance'] == 12890.50, f"Got {body}"
    print("  PASS: get_account_balance (savings)")


def test_credit_balance():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/get_account_balance',
                       {'customerId': 'CUST001', 'accountType': 'credit'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['creditLimit'] == 5000, f"Got {body}"
    print("  PASS: get_account_balance (credit)")


def test_transaction_history():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/get_transaction_history',
                       {'customerId': 'CUST001', 'accountType': 'checking', 'count': '5'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['total'] == 5, f"Got {body}"
    print("  PASS: get_transaction_history")


def test_mini_statement():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/get_mini_statement',
                       {'customerId': 'CUST001', 'accountType': 'checking', 'count': '3'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['count'] == 3, f"Got {body}"
    print("  PASS: get_mini_statement")


def test_lock_card():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/lock_card',
                       {'customerId': 'CUST001', 'cardType': 'debit'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['status'] == 'locked', f"Got {body}"
    print("  PASS: lock_card")


def test_report_lost():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/report_lost_stolen',
                       {'customerId': 'CUST001', 'cardType': 'credit', 'reason': 'lost'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert 'referenceNumber' in body, f"Got {body}"
    assert body['status'] == 'blocked', f"Got {body}"
    print("  PASS: report_lost_stolen")


def test_loan_rates_personal():
    event = make_event('/get_loan_rates', {'loanType': 'personal'})
    body = get_body(banking_actions.handler(event, None))
    assert body['minRate'] == 10.99, f"Got {body}"
    assert body['maxRate'] == 18.99, f"Got {body}"
    print("  PASS: get_loan_rates (personal)")


def test_loan_rates_home():
    event = make_event('/get_loan_rates', {'loanType': 'home'})
    body = get_body(banking_actions.handler(event, None))
    assert body['loanType'] == 'home', f"Got {body}"
    print("  PASS: get_loan_rates (home)")


def test_loan_eligibility_eligible():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/check_loan_eligibility',
                       {'customerId': 'CUST001', 'loanType': 'personal',
                        'requestedAmount': '10000', 'termMonths': '36'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['eligible'] is True, f"Got {body}"
    assert 'estimatedEMI' in body, f"Got {body}"
    print("  PASS: check_loan_eligibility (eligible)")


def test_loan_eligibility_over_limit():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/check_loan_eligibility',
                       {'customerId': 'CUST001', 'loanType': 'personal',
                        'requestedAmount': '100000', 'termMonths': '60'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert body['eligible'] is False, f"Got {body}"
    print("  PASS: check_loan_eligibility (over limit)")


def test_transfer_small():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    initial_checking = banking_actions.MOCK_CUSTOMERS['CUST001']['accounts']['checking']['balance']
    initial_savings = banking_actions.MOCK_CUSTOMERS['CUST001']['accounts']['savings']['balance']
    event = make_event('/initiate_transfer',
                       {'customerId': 'CUST001', 'fromAccountType': 'checking',
                        'toAccountType': 'savings', 'amount': '100'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert 'referenceNumber' in body, f"Got {body}"
    assert body['newFromBalance'] == initial_checking - 100, f"Got {body}"
    assert body['newToBalance'] == initial_savings + 100, f"Got {body}"
    print("  PASS: initiate_transfer (small)")


def test_transfer_large_requires_otp():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/initiate_transfer',
                       {'customerId': 'CUST001', 'fromAccountType': 'checking',
                        'toAccountType': 'savings', 'amount': '1000'},
                       session_attrs={'customerId': 'CUST001', 'otpVerified': 'false'})
    body = get_body(banking_actions.handler(event, None))
    assert body.get('requiresOTP') is True, f"Expected requiresOTP=True, got {body}"
    print("  PASS: initiate_transfer (requires OTP for large amount)")


def test_dispute_transaction():
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True
    event = make_event('/dispute_transaction',
                       {'customerId': 'CUST001', 'transactionId': 'TXN001',
                        'reason': 'unauthorized'},
                       session_attrs={'customerId': 'CUST001'})
    body = get_body(banking_actions.handler(event, None))
    assert 'disputeReference' in body, f"Got {body}"
    assert body['status'] == 'filed', f"Got {body}"
    print("  PASS: dispute_transaction")


def test_otp_flow():
    # Send OTP
    event1 = make_event('/send_otp', {'customerId': 'CUST001'},
                        session_attrs={'customerId': 'CUST001'})
    body1 = get_body(banking_actions.handler(event1, None))
    assert body1['sent'] is True, f"Got {body1}"

    # Get OTP from in-memory store (test only)
    stored_otp = banking_actions.OTP_STORE.get('CUST001', {}).get('otp', '000000')

    # Verify OTP
    event2 = make_event('/verify_otp',
                        {'customerId': 'CUST001', 'otp': stored_otp},
                        session_attrs={'customerId': 'CUST001'})
    body2 = get_body(banking_actions.handler(event2, None))
    assert body2['verified'] is True, f"Got {body2}"
    print("  PASS: send_otp + verify_otp")


def test_invalid_path():
    event = make_event('/nonexistent_action', {})
    result = banking_actions.handler(event, None)
    assert result['response']['httpStatusCode'] == 400, f"Got {result}"
    print("  PASS: invalid API path returns 400")


def test_unverified_balance():
    banking_actions.MOCK_CUSTOMERS['CUST002']['verified'] = False
    event = make_event('/get_account_balance',
                       {'customerId': 'CUST002', 'accountType': 'checking'},
                       session_attrs={'customerId': 'CUST002'})
    body = get_body(banking_actions.handler(event, None))
    assert 'error' in body, f"Expected error for unverified customer, got {body}"
    print("  PASS: unverified customer blocked from balance")


if __name__ == '__main__':
    tests = [
        test_verify_customer,
        test_get_balance,
        test_savings_balance,
        test_credit_balance,
        test_transaction_history,
        test_mini_statement,
        test_lock_card,
        test_report_lost,
        test_loan_rates_personal,
        test_loan_rates_home,
        test_loan_eligibility_eligible,
        test_loan_eligibility_over_limit,
        test_transfer_small,
        test_transfer_large_requires_otp,
        test_dispute_transaction,
        test_otp_flow,
        test_invalid_path,
        test_unverified_balance,
    ]

    print("=" * 56)
    print("  SecureBank Banking Action Group — Unit Tests")
    print("=" * 56)
    print()

    passed = 0
    failed = 0
    for test_fn in tests:
        try:
            test_fn()
            passed += 1
        except Exception as e:
            print(f"  FAIL: {test_fn.__name__}: {e}")
            failed += 1

    print()
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)} tests")
    print("=" * 56)
    sys.exit(1 if failed > 0 else 0)


def test_otp_is_never_logged_and_locks_after_three_wrong_tries(caplog):
    caplog.set_level('INFO')
    banking_actions.send_otp('CUST001', {}, {})
    code = banking_actions.OTP_STORE['CUST001']['otp']
    assert code not in caplog.text
    for _ in range(3):
        assert banking_actions.verify_otp('CUST001', {'otp': '000000' if code != '000000' else '111111'}, {})['verified'] is False
    # fourth try, even with the right code, is refused and the code is discarded
    res = banking_actions.verify_otp('CUST001', {'otp': code}, {})
    assert res['verified'] is False and 'CUST001' not in banking_actions.OTP_STORE
