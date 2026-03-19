"""
CCAS-AWS Banking AI — Nova Sonic Voice Handler
Handles real-time bidirectional audio streaming with Amazon Nova Sonic.
Integrates with Bedrock Agent for banking conversation orchestration.

Nova Sonic provides speech-to-speech in a single model call with minimal latency,
eliminating the traditional STT → LLM → TTS chain.
"""

import asyncio
import base64
import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta

import boto3
from botocore.config import Config

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# AWS clients
region = os.environ.get('AWS_REGION_NAME', 'us-east-1')
bedrock_rt = boto3.client('bedrock-runtime', region_name=region,
                          config=Config(read_timeout=300))
bedrock_agent_rt = boto3.client('bedrock-agent-runtime', region_name=region)
dynamodb = boto3.resource('dynamodb', region_name=region)
s3 = boto3.client('s3', region_name=region)

NOVA_SONIC_MODEL_ID = os.environ.get('NOVA_SONIC_MODEL_ID', 'amazon.nova-sonic-v1:0')
AGENT_ID = os.environ.get('AGENT_ID', '')
AGENT_ALIAS_ID = os.environ.get('AGENT_ALIAS_ID', '')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')
CONVERSATION_TABLE = os.environ.get('CONVERSATION_TABLE', 'ccas-banking-conversations')
AUDIO_BUCKET = os.environ.get('AUDIO_BUCKET', '')

session_table = dynamodb.Table(SESSION_TABLE)
conversation_table = dynamodb.Table(CONVERSATION_TABLE)

# Banking agent system prompt for Nova Sonic voice interactions
SYSTEM_PROMPT = """You are Aria, SecureBank's AI voice assistant. You help customers with banking
inquiries over the phone. Keep your responses concise and conversational since customers are on a call.

Key behaviors:
- Speak naturally and clearly, as if in a phone conversation
- Avoid using bullet points or markdown formatting — use natural speech
- Confirm important actions before executing them
- Always verify customer identity before accessing account information
- For transfers over $500, require OTP verification
- Be empathetic and professional
- If you cannot help, offer to transfer to a human agent

You can help with: account balances, transaction history, card services (lock/unlock/report),
fund transfers, loan information, and general banking questions."""


def handler(event, context):
    """
    Main handler for Nova Sonic voice interactions.

    This function is invoked by:
    1. Amazon Connect contact flow (via Lambda)
    2. Chime SDK (for WebRTC streaming)

    For real Nova Sonic bidirectional streaming, use invoke_model_with_bidirectional_stream.
    This handler manages the session state and orchestrates the conversation.
    """
    logger.info(f"Nova Sonic handler event: {json.dumps(event, default=str)}")

    event_type = event.get('eventType', 'text')  # 'audio', 'text', 'connect'

    if event_type == 'connect':
        return handle_connect(event, context)
    elif event_type == 'audio':
        return handle_audio_turn(event, context)
    elif event_type == 'text':
        return handle_text_turn(event, context)
    elif event_type == 'disconnect':
        return handle_disconnect(event, context)
    else:
        return {'statusCode': 400, 'body': f'Unknown event type: {event_type}'}


def handle_connect(event, context):
    """Handle new call connection — initialize session."""
    session_id = event.get('sessionId', str(uuid.uuid4()))
    contact_id = event.get('contactId', '')
    caller_id = event.get('callerId', '')

    session_data = {
        'sessionId': session_id,
        'contactId': contact_id,
        'callerId': caller_id,
        'channel': 'voice',
        'startTime': datetime.now(timezone.utc).isoformat(),
        'status': 'active',
        'verified': False,
        'customerId': '',
        'turnCount': 0,
        'ttl': int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
    }

    session_table.put_item(Item=session_data)
    logger.info(f"New voice session created: {session_id}")

    # Generate welcome message via Nova Sonic
    welcome_text = (
        "Hello! Thank you for calling SecureBank. I'm Aria, your AI banking assistant. "
        "I can help you with your account balance, transactions, card services, transfers, "
        "and more. How can I help you today?"
    )

    audio_response = _synthesize_speech(welcome_text)

    return {
        'statusCode': 200,
        'sessionId': session_id,
        'welcomeAudio': audio_response,
        'welcomeText': welcome_text,
    }


def handle_audio_turn(event, context):
    """
    Handle an audio input turn using Nova Sonic bidirectional streaming.

    Nova Sonic processes the audio end-to-end:
    1. Speech recognition (STT)
    2. Understanding + reasoning
    3. Response generation
    4. Speech synthesis (TTS)
    All in a single model invocation with sub-second latency.
    """
    session_id = event.get('sessionId', '')
    audio_data_b64 = event.get('audioData', '')  # Base64 encoded PCM audio
    audio_format = event.get('audioFormat', 'audio/lpcm;rate=8000;channel=1;sample-size=2')

    if not audio_data_b64:
        return {'statusCode': 400, 'error': 'No audio data provided'}

    session = _get_session(session_id)
    if not session:
        return {'statusCode': 404, 'error': 'Session not found'}

    # Get conversation history for context
    history = _get_conversation_history(session_id)

    # Build Nova Sonic request with bidirectional streaming
    request_payload = _build_nova_sonic_request(
        audio_data=base64.b64decode(audio_data_b64),
        audio_format=audio_format,
        session=session,
        history=history,
    )

    try:
        response = _invoke_nova_sonic(request_payload)

        # Extract transcript and audio from Nova Sonic response
        transcript = response.get('transcript', '')
        response_text = response.get('responseText', '')
        response_audio_b64 = response.get('responseAudio', '')

        # Check if the agent needs to perform banking actions
        if _needs_agent_action(transcript):
            agent_response = _invoke_bedrock_agent(session_id, transcript, session)
            response_text = agent_response
            # Re-synthesize with agent response
            response_audio_b64 = _synthesize_speech(response_text)

        # Save conversation turn
        _save_conversation_turn(session_id, transcript, response_text)

        # Update session
        session_table.update_item(
            Key={'sessionId': session_id},
            UpdateExpression='SET turnCount = turnCount + :one, lastActivity = :ts',
            ExpressionAttributeValues={':one': 1, ':ts': datetime.now(timezone.utc).isoformat()},
        )

        return {
            'statusCode': 200,
            'sessionId': session_id,
            'inputTranscript': transcript,
            'responseText': response_text,
            'responseAudio': response_audio_b64,
            'turnComplete': True,
        }

    except Exception as e:
        logger.error(f"Nova Sonic error: {e}", exc_info=True)
        fallback_text = "I'm sorry, I had trouble processing that. Could you please repeat?"
        return {
            'statusCode': 200,
            'sessionId': session_id,
            'responseText': fallback_text,
            'responseAudio': _synthesize_speech(fallback_text),
        }


def handle_text_turn(event, context):
    """
    Handle text input (used when Connect sends transcribed text or for testing).
    Invokes Bedrock Agent for reasoning and Nova Sonic for TTS.
    """
    session_id = event.get('sessionId', str(uuid.uuid4()))
    user_text = event.get('text', '')
    channel = event.get('channel', 'voice')

    if not user_text:
        return {'statusCode': 400, 'error': 'No text provided'}

    session = _get_session(session_id)
    if not session:
        # Auto-create session for new conversations
        session = _create_session(session_id, channel)

    try:
        # Invoke Bedrock Agent for banking operations
        agent_response = _invoke_bedrock_agent(session_id, user_text, session)

        # Synthesize speech for voice channel
        audio_response = None
        if channel == 'voice':
            audio_response = _synthesize_speech(agent_response)

        # Save conversation turn
        _save_conversation_turn(session_id, user_text, agent_response)

        return {
            'statusCode': 200,
            'sessionId': session_id,
            'responseText': agent_response,
            'responseAudio': audio_response,
            'turnComplete': True,
        }

    except Exception as e:
        logger.error(f"Error handling text turn: {e}", exc_info=True)
        fallback = "I'm sorry, I couldn't process your request. Please try again."
        return {
            'statusCode': 200,
            'sessionId': session_id,
            'responseText': fallback,
            'responseAudio': _synthesize_speech(fallback) if channel == 'voice' else None,
        }


def handle_disconnect(event, context):
    """Handle call disconnect — finalize session."""
    session_id = event.get('sessionId', '')

    session_table.update_item(
        Key={'sessionId': session_id},
        UpdateExpression='SET #s = :ended, endTime = :ts',
        ExpressionAttributeNames={'#s': 'status'},
        ExpressionAttributeValues={
            ':ended': 'ended',
            ':ts': datetime.now(timezone.utc).isoformat(),
        },
    )

    logger.info(f"Voice session ended: {session_id}")
    return {'statusCode': 200, 'message': 'Session ended'}


# ─── Nova Sonic Integration ───────────────────────────────────────────────────

def _build_nova_sonic_request(audio_data, audio_format, session, history):
    """Build the Nova Sonic InvokeModelWithBidirectionalStream request payload."""

    # Build conversation messages
    messages = []

    # Add history (last 10 turns for context)
    for turn in history[-10:]:
        messages.append({'role': 'user', 'content': [{'text': turn['userText']}]})
        messages.append({'role': 'assistant', 'content': [{'text': turn['agentText']}]})

    # Nova Sonic streaming event format
    return {
        'modelId': NOVA_SONIC_MODEL_ID,
        'body': json.dumps({
            'schemaVersion': 'messages-v1',
            'system': [{'text': SYSTEM_PROMPT}],
            'messages': messages,
            'audioOutput': {
                'mediaType': 'audio/lpcm',
                'sampleRateHertz': 8000,
                'sampleSizeBits': 16,
                'channelCount': 1,
                'voiceId': 'Tiffany',
                'encoding': 'base64',
            },
        }),
        'audioInput': {
            'data': base64.b64encode(audio_data).decode('utf-8'),
            'mediaType': audio_format,
        },
    }


def _invoke_nova_sonic(request_payload):
    """
    Invoke Nova Sonic with bidirectional streaming.
    Returns transcript and audio response.

    Note: For production, use the actual AWS SDK bidirectional streaming API.
    This uses invoke_model as a fallback for sync Lambda invocations.
    """
    try:
        # For bidirectional streaming in Lambda, use the event-stream approach
        # In production with WebSocket/Chime SDK, use InvokeModelWithBidirectionalStream
        response = bedrock_rt.invoke_model(
            modelId=NOVA_SONIC_MODEL_ID,
            body=json.dumps({
                'schemaVersion': 'messages-v1',
                'system': [{'text': SYSTEM_PROMPT}],
                'messages': request_payload.get('messages', []),
                'audioOutput': {
                    'voiceId': 'Tiffany',
                    'mediaType': 'audio/lpcm',
                    'sampleRateHertz': 8000,
                    'sampleSizeBits': 16,
                    'channelCount': 1,
                    'encoding': 'base64',
                },
                'audioInput': request_payload.get('audioInput', {}),
            }),
            contentType='application/json',
            accept='application/json',
        )

        result = json.loads(response['body'].read())
        return {
            'transcript': result.get('inputTranscript', ''),
            'responseText': result.get('output', {}).get('message', {}).get('content', [{}])[0].get('text', ''),
            'responseAudio': result.get('audioOutput', {}).get('data', ''),
        }
    except Exception as e:
        logger.warning(f"Nova Sonic invocation error (falling back to text): {e}")
        return {'transcript': '', 'responseText': '', 'responseAudio': ''}


def _synthesize_speech(text):
    """
    Synthesize speech using Nova Sonic TTS capability.
    Returns base64-encoded audio.
    """
    try:
        response = bedrock_rt.invoke_model(
            modelId=NOVA_SONIC_MODEL_ID,
            body=json.dumps({
                'schemaVersion': 'messages-v1',
                'messages': [{'role': 'user', 'content': [{'text': text}]}],
                'system': [{'text': 'Convert the following text to natural speech.'}],
                'audioOutput': {
                    'voiceId': 'Tiffany',
                    'mediaType': 'audio/lpcm',
                    'sampleRateHertz': 8000,
                    'sampleSizeBits': 16,
                    'channelCount': 1,
                    'encoding': 'base64',
                },
            }),
            contentType='application/json',
            accept='application/json',
        )
        result = json.loads(response['body'].read())
        return result.get('audioOutput', {}).get('data', '')
    except Exception as e:
        logger.warning(f"Speech synthesis error: {e}")
        return ''


# ─── Bedrock Agent Integration ────────────────────────────────────────────────

def _invoke_bedrock_agent(session_id, user_text, session):
    """Invoke Bedrock Agent for banking operations."""
    session_state = {
        'sessionAttributes': {
            'customerId': session.get('customerId', ''),
            'verified': str(session.get('verified', False)).lower(),
            'channel': 'voice',
            'otpVerified': str(session.get('otpVerified', False)).lower(),
        },
    }

    response = bedrock_agent_rt.invoke_agent(
        agentId=AGENT_ID,
        agentAliasId=AGENT_ALIAS_ID,
        sessionId=session_id,
        inputText=user_text,
        sessionState=session_state,
        enableTrace=False,
    )

    # Collect streaming response
    full_response = ''
    for event in response.get('completion', []):
        chunk = event.get('chunk', {})
        if 'bytes' in chunk:
            full_response += chunk['bytes'].decode('utf-8')

    return full_response or "I couldn't process your request. Please try again."


# ─── Session & Conversation Management ───────────────────────────────────────

def _get_session(session_id):
    try:
        result = session_table.get_item(Key={'sessionId': session_id})
        return result.get('Item')
    except Exception as e:
        logger.error(f"Failed to get session: {e}")
        return None


def _create_session(session_id, channel='voice'):
    session = {
        'sessionId': session_id,
        'channel': channel,
        'startTime': datetime.now(timezone.utc).isoformat(),
        'status': 'active',
        'verified': False,
        'customerId': '',
        'turnCount': 0,
        'ttl': int((datetime.now(timezone.utc) + timedelta(hours=2)).timestamp()),
    }
    session_table.put_item(Item=session)
    return session


def _get_conversation_history(session_id, limit=10):
    try:
        result = conversation_table.query(
            KeyConditionExpression='sessionId = :sid',
            ExpressionAttributeValues={':sid': session_id},
            ScanIndexForward=False,
            Limit=limit,
        )
        items = result.get('Items', [])
        items.reverse()
        return items
    except Exception as e:
        logger.warning(f"Failed to get conversation history: {e}")
        return []


def _save_conversation_turn(session_id, user_text, agent_text):
    timestamp = datetime.now(timezone.utc).isoformat()
    conversation_table.put_item(Item={
        'sessionId': session_id,
        'timestamp': timestamp,
        'userText': user_text,
        'agentText': agent_text,
        'ttl': int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp()),
    })


def _needs_agent_action(transcript):
    """
    Determine if the transcript requires Bedrock Agent action group invocation
    vs. simple Nova Sonic conversational response.
    """
    action_keywords = [
        'balance', 'transaction', 'transfer', 'send money', 'card', 'lock', 'unlock',
        'loan', 'statement', 'dispute', 'lost', 'stolen', 'account', 'payment',
        'withdraw', 'deposit', 'borrow', 'rate', 'interest',
    ]
    transcript_lower = transcript.lower()
    return any(kw in transcript_lower for kw in action_keywords)
