"""
CCAS-AWS Banking AI — WebSocket $connect Handler
Handles new WebSocket connections from chat clients.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')
session_table = dynamodb.Table(SESSION_TABLE)


def handler(event, context):
    connection_id = event['requestContext']['connectionId']
    query_params = event.get('queryStringParameters') or {}
    customer_id = query_params.get('customerId', '')

    logger.info(f"New WebSocket connection: {connection_id}, customerId: {customer_id}")

    session_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    session_table.put_item(Item={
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
    })

    return {'statusCode': 200}
