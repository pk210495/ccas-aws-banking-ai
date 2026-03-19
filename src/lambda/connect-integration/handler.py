"""
CCAS-AWS Banking AI — Amazon Connect + Lex Bridge Handler
Routes Amazon Connect/Lex V2 intents to Bedrock Agent.
Handles multi-turn conversations over voice channel.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

region = os.environ.get('AWS_DEFAULT_REGION', 'us-east-1')
bedrock_agent_rt = boto3.client('bedrock-agent-runtime', region_name=region)
dynamodb = boto3.resource('dynamodb', region_name=region)
lambda_client = boto3.client('lambda', region_name=region)

AGENT_ID = os.environ.get('AGENT_ID', '')
AGENT_ALIAS_ID = os.environ.get('AGENT_ALIAS_ID', '')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')
CONVERSATION_TABLE = os.environ.get('CONVERSATION_TABLE', 'ccas-banking-conversations')
NOVA_SONIC_FUNCTION = os.environ.get('NOVA_SONIC_FUNCTION', '')

session_table = dynamodb.Table(SESSION_TABLE)
conversation_table = dynamodb.Table(CONVERSATION_TABLE)

DIRECT_INTENT_NAMES = {'SpeakToAgent', 'Goodbye', 'Welcome', 'FallbackIntent'}


def handler(event, context):
    """
    Main handler for Lex V2 fulfillment from Amazon Connect.

    Lex event structure:
    - intentName: detected intent
    - slots: filled slot values
    - sessionState: session attributes and dialog state
    - inputTranscript: what the customer said
    """
    logger.info(f"Connect/Lex event: {json.dumps(event, default=str)}")

    intent_name = event['sessionState']['intent']['name']
    session_id = event.get('sessionId', str(uuid.uuid4()))
    input_transcript = event.get('inputTranscript', '')
    session_attributes = event.get('sessionState', {}).get('sessionAttributes', {})
    slots = event['sessionState']['intent'].get('slots', {})

    logger.info(f"Intent: {intent_name}, Input: {input_transcript}")

    # Handle direct intents (no Bedrock Agent needed)
    if intent_name == 'SpeakToAgent':
        return _handle_speak_to_agent(event, session_id)
    if intent_name == 'Goodbye':
        return _handle_goodbye(event, session_id)
    if intent_name == 'Welcome':
        return _handle_welcome(event, session_id)
    if intent_name == 'FallbackIntent':
        return _handle_fallback(event, session_id)

    # All banking intents → Bedrock Agent
    return _invoke_agent_for_lex(
        event=event,
        session_id=session_id,
        user_text=input_transcript,
        intent_name=intent_name,
        slots=slots,
        session_attributes=session_attributes,
    )


def _invoke_agent_for_lex(event, session_id, user_text, intent_name, slots, session_attributes):
    """Invoke Bedrock Agent and format response for Lex V2."""

    # Enrich user text with slot context for better agent understanding
    enriched_text = _enrich_with_slots(user_text, intent_name, slots)

    session_state_attrs = {
        'customerId': session_attributes.get('customerId', ''),
        'verified': session_attributes.get('verified', 'false'),
        'channel': 'voice',
        'otpVerified': session_attributes.get('otpVerified', 'false'),
        'intent': intent_name,
    }

    try:
        response = bedrock_agent_rt.invoke_agent(
            agentId=AGENT_ID,
            agentAliasId=AGENT_ALIAS_ID,
            sessionId=session_id,
            inputText=enriched_text,
            sessionState={
                'sessionAttributes': session_state_attrs,
            },
            enableTrace=False,
        )

        agent_response = ''
        updated_session_attrs = {}

        for event_item in response.get('completion', []):
            if 'chunk' in event_item:
                chunk = event_item['chunk']
                if 'bytes' in chunk:
                    agent_response += chunk['bytes'].decode('utf-8')
            if 'returnControl' in event_item:
                # Agent returned session attribute updates
                control = event_item['returnControl']
                logger.info(f"Agent returnControl: {control}")

        if not agent_response:
            agent_response = "I'm sorry, I couldn't process that request. Could you please repeat?"

        # Save conversation turn
        _save_turn(session_id, user_text, agent_response, intent_name)

        # Update session attributes
        updated_attrs = {**session_attributes}
        if updated_session_attrs:
            updated_attrs.update(updated_session_attrs)

        return _lex_response(
            event=event,
            message=agent_response,
            session_attributes=updated_attrs,
            fulfillment_state='Fulfilled',
        )

    except Exception as e:
        logger.error(f"Agent invocation error: {e}", exc_info=True)
        return _lex_response(
            event=event,
            message="I'm experiencing a technical issue. Please try again or say 'speak to agent'.",
            session_attributes=session_attributes,
            fulfillment_state='Failed',
        )


def _handle_speak_to_agent(event, session_id):
    """Transfer to human agent."""
    logger.info(f"Customer requesting human agent: {session_id}")
    return _lex_response(
        event=event,
        message="I'll transfer you to a customer service representative now. Please hold.",
        session_attributes={'transferToAgent': 'true'},
        fulfillment_state='Fulfilled',
    )


def _handle_goodbye(event, session_id):
    """End conversation gracefully."""
    return _lex_response(
        event=event,
        message="Thank you for banking with SecureBank. Have a great day! Goodbye.",
        session_attributes={},
        fulfillment_state='Fulfilled',
        dialog_action_type='Close',
    )


def _handle_welcome(event, session_id):
    """Handle initial greeting."""
    session_attributes = event.get('sessionState', {}).get('sessionAttributes', {})
    return _lex_response(
        event=event,
        message=(
            "Welcome to SecureBank! I'm Aria, your AI banking assistant. "
            "I can help you check balances, view transactions, manage your cards, "
            "transfer funds, and more. How can I assist you today?"
        ),
        session_attributes=session_attributes,
        fulfillment_state='Fulfilled',
    )


def _handle_fallback(event, session_id):
    """Handle unrecognized intents."""
    session_attributes = event.get('sessionState', {}).get('sessionAttributes', {})
    turn_count = int(session_attributes.get('fallbackCount', '0')) + 1
    session_attributes['fallbackCount'] = str(turn_count)

    if turn_count >= 3:
        return _lex_response(
            event=event,
            message="I'm having trouble understanding. Let me transfer you to a representative.",
            session_attributes={'transferToAgent': 'true'},
            fulfillment_state='Fulfilled',
        )

    return _lex_response(
        event=event,
        message=(
            "I didn't quite catch that. I can help with account balances, transactions, "
            "card services, transfers, and loans. What would you like to do?"
        ),
        session_attributes=session_attributes,
        fulfillment_state='Fulfilled',
    )


def _enrich_with_slots(user_text, intent_name, slots):
    """Add slot context to user text for better agent understanding."""
    extras = []
    for slot_name, slot_value in (slots or {}).items():
        if slot_value and slot_value.get('value', {}).get('interpretedValue'):
            val = slot_value['value']['interpretedValue']
            extras.append(f"{slot_name}: {val}")

    if extras:
        return f"{user_text} (Context: {', '.join(extras)})"
    return user_text


def _save_turn(session_id, user_text, agent_text, intent_name=''):
    timestamp = datetime.now(timezone.utc).isoformat()
    conversation_table.put_item(Item={
        'sessionId': session_id,
        'timestamp': timestamp,
        'userText': user_text[:2000],
        'agentText': agent_text[:4000],
        'intentName': intent_name,
        'channel': 'voice',
        'ttl': int((datetime.now(timezone.utc) + timedelta(days=90)).timestamp()),
    })


def _lex_response(event, message, session_attributes, fulfillment_state='Fulfilled',
                  dialog_action_type='Close'):
    """Build Lex V2 fulfillment response."""
    return {
        'sessionState': {
            'sessionAttributes': session_attributes,
            'dialogAction': {
                'type': dialog_action_type,
            },
            'intent': {
                'name': event['sessionState']['intent']['name'],
                'state': fulfillment_state,
            },
        },
        'messages': [
            {
                'contentType': 'PlainText',
                'content': message,
            }
        ],
    }
