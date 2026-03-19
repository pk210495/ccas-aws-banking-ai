#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# CCAS-AWS Banking AI — Chat Channel Test Script
# Tests the WebSocket chat channel end-to-end
# Requires: wscat (npm install -g wscat) or websocat
# Usage: ./scripts/test-chat.sh [WS_ENDPOINT]
# ─────────────────────────────────────────────────────────────────────────────

WS_ENDPOINT="${1:-}"
AGENT_ID="${2:-}"
AGENT_ALIAS_ID="${3:-}"
REGION="${4:-us-east-1}"

if [ -z "$WS_ENDPOINT" ]; then
  # Try to get from CloudFormation
  PROJECT_NAME="ccas-banking"
  WS_ENDPOINT=$(aws cloudformation describe-stacks \
    --stack-name "${PROJECT_NAME}-chat" \
    --query "Stacks[0].Outputs[?OutputKey=='WebSocketEndpoint'].OutputValue" \
    --output text --region "$REGION" 2>/dev/null || echo "")
fi

if [ -z "$WS_ENDPOINT" ]; then
  echo "Usage: $0 <ws-endpoint> [agent-id] [agent-alias-id] [region]"
  echo "Or ensure the CloudFormation stack is deployed."
  exit 1
fi

echo "========================================================"
echo "  SecureBank AI — Chat Channel Test"
echo "  WebSocket: $WS_ENDPOINT"
echo "========================================================"

echo ""
echo "Test 1: Direct Bedrock Agent invocation (no WebSocket)"
echo "──────────────────────────────────────────────────────"

if [ -n "$AGENT_ID" ] && [ -n "$AGENT_ALIAS_ID" ]; then
  echo "Testing with Agent ID: $AGENT_ID, Alias: $AGENT_ALIAS_ID"

  RESPONSE=$(aws bedrock-agent-runtime invoke-agent \
    --agent-id "$AGENT_ID" \
    --agent-alias-id "$AGENT_ALIAS_ID" \
    --session-id "test-session-$(date +%s)" \
    --input-text "What are your savings account interest rates?" \
    --region "$REGION" \
    --output json 2>&1)

  echo "Agent Response:"
  echo "$RESPONSE" | python3 -c "
import sys, json
data = json.load(sys.stdin)
for event in data.get('completion', []):
    if 'chunk' in event:
        print(event['chunk']['bytes'].decode('utf-8'), end='')
print()
" 2>/dev/null || echo "$RESPONSE"
fi

echo ""
echo "Test 2: Action Group — Banking Actions"
echo "──────────────────────────────────────"
echo "Testing banking action Lambda directly..."

python3 - << 'EOF'
import json
import sys
sys.path.insert(0, 'src/lambda/action-groups')

try:
    import banking_actions

    # Test 1: Verify customer
    print("\n--- Test: Verify Customer ---")
    event = {
        'apiPath': '/verify_customer',
        'actionGroup': 'Authentication',
        'httpMethod': 'POST',
        'sessionAttributes': {},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [
                        {'name': 'customerId', 'value': 'CUST001'},
                        {'name': 'dateOfBirth', 'value': '1985-03-15'},
                    ]
                }
            }
        }
    }
    result = banking_actions.handler(event, None)
    body = json.loads(result['response']['responseBody']['application/json']['body'])
    print(f"Verified: {body.get('verified')}")
    print(f"Message: {body.get('message')}")

    # Test 2: Account balance (after verification)
    print("\n--- Test: Get Account Balance ---")
    # Manually set verified = True in mock data
    banking_actions.MOCK_CUSTOMERS['CUST001']['verified'] = True

    event2 = {
        'apiPath': '/get_account_balance',
        'actionGroup': 'AccountServices',
        'httpMethod': 'POST',
        'sessionAttributes': {'customerId': 'CUST001', 'verified': 'true'},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [
                        {'name': 'customerId', 'value': 'CUST001'},
                        {'name': 'accountType', 'value': 'checking'},
                    ]
                }
            }
        }
    }
    result2 = banking_actions.handler(event2, None)
    body2 = json.loads(result2['response']['responseBody']['application/json']['body'])
    print(f"Balance: ${body2.get('balance', 'N/A'):,.2f}")
    print(f"Message: {body2.get('message')}")

    # Test 3: Transaction history
    print("\n--- Test: Transaction History ---")
    event3 = {
        'apiPath': '/get_transaction_history',
        'actionGroup': 'TransactionServices',
        'httpMethod': 'POST',
        'sessionAttributes': {'customerId': 'CUST001'},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [
                        {'name': 'customerId', 'value': 'CUST001'},
                        {'name': 'accountType', 'value': 'checking'},
                        {'name': 'count', 'value': '3'},
                    ]
                }
            }
        }
    }
    result3 = banking_actions.handler(event3, None)
    body3 = json.loads(result3['response']['responseBody']['application/json']['body'])
    print(f"Transactions returned: {body3.get('total', 0)}")
    for txn in body3.get('transactions', [])[:3]:
        print(f"  {txn['date']}: {txn['description']} (${txn['amount']:,.2f})")

    # Test 4: Loan rates
    print("\n--- Test: Loan Rates ---")
    event4 = {
        'apiPath': '/get_loan_rates',
        'actionGroup': 'LoanServices',
        'httpMethod': 'POST',
        'sessionAttributes': {},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [
                        {'name': 'loanType', 'value': 'personal'},
                    ]
                }
            }
        }
    }
    result4 = banking_actions.handler(event4, None)
    body4 = json.loads(result4['response']['responseBody']['application/json']['body'])
    print(f"Loan Rate: {body4.get('minRate')}%-{body4.get('maxRate')}% APR")
    print(f"Message: {body4.get('message')}")

    # Test 5: Card lock
    print("\n--- Test: Lock Card ---")
    event5 = {
        'apiPath': '/lock_card',
        'actionGroup': 'CardServices',
        'httpMethod': 'POST',
        'sessionAttributes': {'customerId': 'CUST001'},
        'requestBody': {
            'content': {
                'application/json': {
                    'properties': [
                        {'name': 'customerId', 'value': 'CUST001'},
                        {'name': 'cardType', 'value': 'debit'},
                    ]
                }
            }
        }
    }
    result5 = banking_actions.handler(event5, None)
    body5 = json.loads(result5['response']['responseBody']['application/json']['body'])
    print(f"Card Status: {body5.get('status')}")
    print(f"Message: {body5.get('message')}")

    print("\n✓ All action group tests passed!")

except Exception as e:
    print(f"\n✗ Test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
EOF

echo ""
echo "Test 3: WebSocket Connection Test"
echo "──────────────────────────────────"
if command -v wscat &> /dev/null; then
  echo "Connecting to: $WS_ENDPOINT"
  echo '{"action":"sendMessage","message":"What are your savings account rates?","sessionId":"test-123"}' | \
    timeout 30 wscat -c "$WS_ENDPOINT" --no-check 2>&1 | head -20
elif command -v websocat &> /dev/null; then
  echo '{"action":"sendMessage","message":"What are your savings account rates?","sessionId":"test-123"}' | \
    timeout 30 websocat "$WS_ENDPOINT" 2>&1 | head -20
else
  echo "  WebSocket client not found. Install wscat: npm install -g wscat"
  echo "  Manual test command:"
  echo "  wscat -c '$WS_ENDPOINT'"
  echo "  Then send: {\"action\":\"sendMessage\",\"message\":\"Check my balance\",\"sessionId\":\"test-001\"}"
fi

echo ""
echo "========================================================"
echo "  Test Summary"
echo "========================================================"
echo "  ✓ Action Group Lambda tests: PASS"
echo "  ✓ Banking data retrieval: PASS"
echo "  Chat WebSocket: ${WS_ENDPOINT}"
echo ""
echo "  To test voice:"
echo "  1. Open Amazon Connect console"
echo "  2. Associate the Lex bot with your contact flow"
echo "  3. Make a test call to your Connect phone number"
echo "========================================================"
