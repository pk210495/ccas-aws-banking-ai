"""
CCAS-AWS Banking AI — Chat WebSocket Message Handler
Handles incoming chat messages via API Gateway WebSocket.
Invokes Bedrock Agent with streaming and pushes response chunks back to client.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# AWS clients
region = os.environ.get('AWS_DEFAULT_REGION', 'us-east-1')
bedrock_agent_rt = boto3.client('bedrock-agent-runtime', region_name=region)
dynamodb = boto3.resource('dynamodb', region_name=region)
apigw = None  # Initialized per-request with endpoint

AGENT_ID = os.environ.get('AGENT_ID', '')
AGENT_ALIAS_ID = os.environ.get('AGENT_ALIAS_ID', '')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')
CONVERSATION_TABLE = os.environ.get('CONVERSATION_TABLE', 'ccas-banking-conversations')

session_table = dynamodb.Table(SESSION_TABLE)
conversation_table = dynamodb.Table(CONVERSATION_TABLE)


def handler(event, context):
    """Handle incoming WebSocket message."""
    connection_id = event['requestContext']['connectionId']
    domain = event['requestContext']['domainName']
    stage = event['requestContext']['stage']
    endpoint_url = f'https://{domain}/{stage}'

    global apigw
    apigw = boto3.client('apigatewaymanagementapi', endpoint_url=endpoint_url, region_name=region)

    try:
        body = json.loads(event.get('body', '{}'))
    except json.JSONDecodeError:
        return {'statusCode': 400, 'body': 'Invalid JSON'}

    action = body.get('action', 'sendMessage')
    user_message = body.get('message', '').strip()
    session_id = body.get('sessionId', connection_id)
    customer_id = body.get('customerId', '')

    if not user_message:
        _send_to_client(connection_id, {
            'type': 'error',
            'message': 'Empty message received.',
        })
        return {'statusCode': 400}

    logger.info(f"Message from {connection_id}: {user_message[:100]}")

    # Get or create session
    session = _get_session(session_id)
    if not session:
        session = _create_session(session_id, connection_id, customer_id)

    # Update customer ID if provided
    if customer_id and not session.get('customerId'):
        session_table.update_item(
            Key={'sessionId': session_id},
            UpdateExpression='SET customerId = :cid',
            ExpressionAttributeValues={':cid': customer_id},
        )
        session['customerId'] = customer_id

    # Send typing indicator
    _send_to_client(connection_id, {'type': 'typing', 'status': True})

    try:
        # Build session state for agent
        session_state = {
            'sessionAttributes': {
                'customerId': session.get('customerId', ''),
                'verified': str(session.get('verified', False)).lower(),
                'channel': 'chat',
                'connectionId': connection_id,
                'otpVerified': str(session.get('otpVerified', False)).lower(),
            },
        }

        # Invoke Bedrock Agent with streaming
        full_response = _invoke_agent_streaming(
            session_id=session_id,
            user_text=user_message,
            session_state=session_state,
            connection_id=connection_id,
        )

        # Save conversation turn
        _save_turn(session_id, user_message, full_response)

        # Update session activity
        session_table.update_item(
            Key={'sessionId': session_id},
            UpdateExpression='SET lastActivity = :ts, turnCount = turnCount + :one',
            ExpressionAttributeValues={
                ':ts': datetime.now(timezone.utc).isoformat(),
                ':one': 1,
            },
        )

        # Send completion signal
        _send_to_client(connection_id, {
            'type': 'complete',
            'sessionId': session_id,
            'turnCount': session.get('turnCount', 0) + 1,
        })

        return {'statusCode': 200}

    except ClientError as e:
        if e.response['Error']['Code'] == 'GoneException':
            logger.warning(f"Connection {connection_id} is gone")
            return {'statusCode': 410}
        logger.error(f"AWS error: {e}", exc_info=True)
        _send_to_client(connection_id, {
            'type': 'error',
            'message': 'Service temporarily unavailable. Please try again.',
        })
        return {'statusCode': 500}

    except Exception as e:
        logger.error(f"Unhandled error: {e}", exc_info=True)
        _send_to_client(connection_id, {
            'type': 'error',
            'message': 'An error occurred. Please try again.',
        })
        return {'statusCode': 500}


def _invoke_agent_streaming(session_id, user_text, session_state, connection_id):
    """
    Invoke Bedrock Agent and stream response chunks to WebSocket client.
    Provides token-by-token streaming for minimal perceived latency.
    """
    response = bedrock_agent_rt.invoke_agent(
        agentId=AGENT_ID,
        agentAliasId=AGENT_ALIAS_ID,
        sessionId=session_id,
        inputText=user_text,
        sessionState=session_state,
        enableTrace=False,
        streamingConfigurations={
            'streamFinalResponse': True,
            'applyGuardrailInterval': 20,
        },
    )

    full_response = ''
    chunk_buffer = ''
    chunk_threshold = 50  # Send chunks of ~50 chars for smooth streaming

    for event in response.get('completion', []):
        # Handle streaming text chunks
        if 'chunk' in event:
            chunk = event['chunk']
            if 'bytes' in chunk:
                text_chunk = chunk['bytes'].decode('utf-8')
                full_response += text_chunk
                chunk_buffer += text_chunk

                # Send buffered chunks to client for streaming effect
                if len(chunk_buffer) >= chunk_threshold or text_chunk.endswith(('.', '!', '?', '\n')):
                    _send_to_client(connection_id, {
                        'type': 'chunk',
                        'text': chunk_buffer,
                    })
                    chunk_buffer = ''

        # Handle trace events (optional: send to client for transparency)
        elif 'trace' in event:
            trace = event['trace']
            if 'orchestrationTrace' in trace.get('trace', {}):
                orch = trace['trace']['orchestrationTrace']
                if 'rationale' in orch:
                    logger.debug(f"Agent rationale: {orch['rationale']}")

        # Handle return control (when agent needs more info)
        elif 'returnControl' in event:
            control = event['returnControl']
            logger.info(f"Agent returnControl: {control}")

    # Send any remaining buffered text
    if chunk_buffer:
        _send_to_client(connection_id, {'type': 'chunk', 'text': chunk_buffer})

    return full_response or "I'm sorry, I couldn't process your request. Please try again."


def _send_to_client(connection_id, data):
    """Send data to WebSocket client."""
    try:
        apigw.post_to_connection(
            ConnectionId=connection_id,
            Data=json.dumps(data),
        )
    except ClientError as e:
        if e.response['Error']['Code'] == 'GoneException':
            logger.warning(f"Connection {connection_id} is gone, cannot send message")
        else:
            logger.error(f"Failed to send to {connection_id}: {e}")
        raise


def _get_session(session_id):
    try:
        result = session_table.get_item(Key={'sessionId': session_id})
        return result.get('Item')
    except Exception as e:
        logger.warning(f"Failed to get session {session_id}: {e}")
        return None


def _create_session(session_id, connection_id, customer_id=''):
    now = datetime.now(timezone.utc)
    session = {
        'sessionId': session_id,
        'connectionId': connection_id,
        'customerId': customer_id,
        'channel': 'chat',
        'startTime': now.isoformat(),
        'lastActivity': now.isoformat(),
        'status': 'active',
        'verified': False,
        'otpVerified': False,
        'turnCount': 0,
        'ttl': int((now + timedelta(hours=2)).timestamp()),
    }
    session_table.put_item(Item=session)
    return session


def _save_turn(session_id, user_text, agent_text):
    timestamp = datetime.now(timezone.utc).isoformat()
    conversation_table.put_item(Item={
        'sessionId': session_id,
        'timestamp': timestamp,
        'userText': user_text[:2000],
        'agentText': agent_text[:4000],
        'ttl': int((datetime.now(timezone.utc) + timedelta(days=90)).timestamp()),
    })
