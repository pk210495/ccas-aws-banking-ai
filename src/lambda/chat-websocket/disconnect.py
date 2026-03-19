"""
CCAS-AWS Banking AI — WebSocket $disconnect Handler
Handles WebSocket disconnections and cleans up session state.
"""

import json
import logging
import os
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Attr

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb')
SESSION_TABLE = os.environ.get('SESSION_TABLE', 'ccas-banking-sessions')
session_table = dynamodb.Table(SESSION_TABLE)


def handler(event, context):
    connection_id = event['requestContext']['connectionId']
    logger.info(f"WebSocket disconnected: {connection_id}")

    # Find session by connectionId and mark as ended
    try:
        result = session_table.scan(
            FilterExpression=Attr('connectionId').eq(connection_id) & Attr('status').eq('active'),
        )
        for item in result.get('Items', []):
            session_table.update_item(
                Key={'sessionId': item['sessionId']},
                UpdateExpression='SET #s = :ended, endTime = :ts',
                ExpressionAttributeNames={'#s': 'status'},
                ExpressionAttributeValues={
                    ':ended': 'ended',
                    ':ts': datetime.now(timezone.utc).isoformat(),
                },
            )
            logger.info(f"Session {item['sessionId']} marked as ended")
    except Exception as e:
        logger.error(f"Error closing session for {connection_id}: {e}")

    return {'statusCode': 200}
