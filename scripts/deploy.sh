#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# CCAS-AWS Banking AI — Complete Deployment Script
# Deploys all CloudFormation stacks in order
# Usage: ./scripts/deploy.sh [REGION] [PROJECT_NAME] [ENVIRONMENT]
# ─────────────────────────────────────────────────────────────────────────────

set -euo pipefail

REGION="${1:-us-east-1}"
PROJECT_NAME="${2:-ccas-banking}"
ENVIRONMENT="${3:-prod}"

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text --region "$REGION")
TEMPLATES_BUCKET="${PROJECT_NAME}-templates-${ACCOUNT_ID}-${REGION}"
ARTIFACTS_BUCKET="${PROJECT_NAME}-artifacts-${ACCOUNT_ID}-${REGION}"

echo "========================================================"
echo "  CCAS-AWS Banking AI — Deployment"
echo "  Region:      $REGION"
echo "  Account:     $ACCOUNT_ID"
echo "  Project:     $PROJECT_NAME"
echo "  Environment: $ENVIRONMENT"
echo "========================================================"

# ─── Step 0: Create bootstrap buckets ─────────────────────────────────────────
echo ""
echo "[0/6] Creating bootstrap S3 buckets..."

aws s3 mb "s3://$TEMPLATES_BUCKET" --region "$REGION" 2>/dev/null || echo "Templates bucket exists."
aws s3 mb "s3://$ARTIFACTS_BUCKET" --region "$REGION" 2>/dev/null || echo "Artifacts bucket exists."

aws s3api put-bucket-versioning \
  --bucket "$TEMPLATES_BUCKET" \
  --versioning-configuration Status=Enabled \
  --region "$REGION"

# ─── Step 1: Package Lambda functions ─────────────────────────────────────────
echo ""
echo "[1/6] Packaging Lambda functions..."

./scripts/package-lambdas.sh "$ARTIFACTS_BUCKET" "$REGION"

# ─── Step 2: Upload CloudFormation templates ───────────────────────────────────
echo ""
echo "[2/6] Uploading CloudFormation templates..."

aws s3 sync infrastructure/ "s3://$TEMPLATES_BUCKET/infrastructure/" \
  --region "$REGION" \
  --exclude "*" \
  --include "*.yaml"

# ─── Step 3: Deploy Foundation Stack ──────────────────────────────────────────
echo ""
echo "[3/6] Deploying Foundation Stack..."

FOUNDATION_STACK="${PROJECT_NAME}-foundation"
aws cloudformation deploy \
  --template-file infrastructure/foundation.yaml \
  --stack-name "$FOUNDATION_STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT_NAME" \
    Environment="$ENVIRONMENT" \
  --no-fail-on-empty-changeset

echo "✓ Foundation stack deployed"

# Get foundation outputs
KB_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBaseBucketName'].OutputValue" \
  --output text --region "$REGION")

KB_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='BedrockKBRoleArn'].OutputValue" \
  --output text --region "$REGION")

echo "  KB Bucket: $KB_BUCKET"

# ─── Step 4: Upload Knowledge Base Content ────────────────────────────────────
echo ""
echo "[4/6] Uploading Knowledge Base content to S3..."

aws s3 sync content/ "s3://$KB_BUCKET/content/" \
  --region "$REGION"

echo "✓ KB content uploaded"

# ─── Step 5: Deploy Knowledge Base Stack ──────────────────────────────────────
echo ""
echo "[5/6] Deploying Knowledge Base Stack..."

KB_STACK="${PROJECT_NAME}-kb"
aws cloudformation deploy \
  --template-file infrastructure/bedrock-kb.yaml \
  --stack-name "$KB_STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT_NAME" \
    EmbeddingModel="amazon.titan-embed-text-v2:0" \
    BedrockKBRoleArn="$KB_ROLE_ARN" \
  --no-fail-on-empty-changeset

echo "✓ Knowledge Base stack deployed"

KB_ID=$(aws cloudformation describe-stacks \
  --stack-name "$KB_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBaseId'].OutputValue" \
  --output text --region "$REGION")

DATASOURCE_ID=$(aws cloudformation describe-stacks \
  --stack-name "$KB_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DataSourceId'].OutputValue" \
  --output text --region "$REGION")

echo "  Knowledge Base ID: $KB_ID"

# Trigger Knowledge Base ingestion
echo "  Triggering KB ingestion..."
aws bedrock-agent start-ingestion-job \
  --knowledge-base-id "$KB_ID" \
  --data-source-id "$DATASOURCE_ID" \
  --region "$REGION" || echo "  (Ingestion already running)"

# ─── Step 6: Deploy Bedrock Agent Stack ───────────────────────────────────────
echo ""
echo "[6/6] Deploying Bedrock Agent Stack..."

ACTION_GROUP_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='ActionGroupLambdaRoleArn'].OutputValue" \
  --output text --region "$REGION")

AGENT_STACK="${PROJECT_NAME}-agent"
aws cloudformation deploy \
  --template-file infrastructure/bedrock-agent.yaml \
  --stack-name "$AGENT_STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT_NAME" \
    KnowledgeBaseId="$KB_ID" \
    ArtifactsBucket="$ARTIFACTS_BUCKET" \
    ActionGroupLambdaRoleArn="$ACTION_GROUP_ROLE_ARN" \
  --no-fail-on-empty-changeset

echo "✓ Bedrock Agent stack deployed"

AGENT_ID=$(aws cloudformation describe-stacks \
  --stack-name "$AGENT_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='AgentId'].OutputValue" \
  --output text --region "$REGION")

AGENT_ALIAS_ID=$(aws cloudformation describe-stacks \
  --stack-name "$AGENT_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='AgentAliasId'].OutputValue" \
  --output text --region "$REGION")

echo "  Agent ID: $AGENT_ID"
echo "  Agent Alias ID: $AGENT_ALIAS_ID"

# Prepare agent for use
echo "  Preparing agent..."
aws bedrock-agent prepare-agent \
  --agent-id "$AGENT_ID" \
  --region "$REGION" || echo "  (Agent already prepared)"

# ─── Deploy Chat API Stack ─────────────────────────────────────────────────────
echo ""
echo "[6b] Deploying Chat API Stack..."

CHAT_WS_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='ChatWebSocketLambdaRoleArn'].OutputValue" \
  --output text --region "$REGION")

SESSION_TABLE="${PROJECT_NAME}-sessions"
CONVERSATION_TABLE="${PROJECT_NAME}-conversations"

CHAT_STACK="${PROJECT_NAME}-chat"
aws cloudformation deploy \
  --template-file infrastructure/chat-api.yaml \
  --stack-name "$CHAT_STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT_NAME" \
    AgentId="$AGENT_ID" \
    AgentAliasId="$AGENT_ALIAS_ID" \
    ArtifactsBucket="$ARTIFACTS_BUCKET" \
    ChatWebSocketLambdaRoleArn="$CHAT_WS_ROLE_ARN" \
    SessionTableName="$SESSION_TABLE" \
    ConversationTableName="$CONVERSATION_TABLE" \
  --no-fail-on-empty-changeset

CHAT_WS_ENDPOINT=$(aws cloudformation describe-stacks \
  --stack-name "$CHAT_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='WebSocketEndpoint'].OutputValue" \
  --output text --region "$REGION")

echo "✓ Chat API stack deployed"
echo "  WebSocket Endpoint: $CHAT_WS_ENDPOINT"

# ─── Deploy Voice Stack ────────────────────────────────────────────────────────
echo ""
echo "[6c] Deploying Voice (Connect + Lex + Nova Sonic) Stack..."

NOVA_SONIC_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='NovaSonicLambdaRoleArn'].OutputValue" \
  --output text --region "$REGION")

CONNECT_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='ConnectLambdaRoleArn'].OutputValue" \
  --output text --region "$REGION")

AUDIO_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='AudioBucketName'].OutputValue" \
  --output text --region "$REGION")

VOICE_STACK="${PROJECT_NAME}-voice"
aws cloudformation deploy \
  --template-file infrastructure/connect-voice.yaml \
  --stack-name "$VOICE_STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT_NAME" \
    AgentId="$AGENT_ID" \
    AgentAliasId="$AGENT_ALIAS_ID" \
    ArtifactsBucket="$ARTIFACTS_BUCKET" \
    NovaSonicLambdaRoleArn="$NOVA_SONIC_ROLE_ARN" \
    ConnectLambdaRoleArn="$CONNECT_ROLE_ARN" \
    SessionTableName="$SESSION_TABLE" \
    ConversationTableName="$CONVERSATION_TABLE" \
    AudioBucketName="$AUDIO_BUCKET" \
  --no-fail-on-empty-changeset

LEX_BOT_ID=$(aws cloudformation describe-stacks \
  --stack-name "$VOICE_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='LexBotId'].OutputValue" \
  --output text --region "$REGION")

LEX_ALIAS_ID=$(aws cloudformation describe-stacks \
  --stack-name "$VOICE_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='LexBotAliasId'].OutputValue" \
  --output text --region "$REGION")

echo "✓ Voice stack deployed"
echo "  Lex Bot ID: $LEX_BOT_ID"
echo "  Lex Bot Alias ID: $LEX_ALIAS_ID"

# ─── Deployment Summary ────────────────────────────────────────────────────────
echo ""
echo "========================================================"
echo "  DEPLOYMENT COMPLETE!"
echo "========================================================"
echo ""
echo "  Project Name:        $PROJECT_NAME"
echo "  Region:              $REGION"
echo "  Account:             $ACCOUNT_ID"
echo ""
echo "  BEDROCK AGENT:"
echo "    Agent ID:          $AGENT_ID"
echo "    Agent Alias ID:    $AGENT_ALIAS_ID"
echo ""
echo "  KNOWLEDGE BASE:"
echo "    KB ID:             $KB_ID"
echo ""
echo "  CHAT CHANNEL:"
echo "    WebSocket URL:     $CHAT_WS_ENDPOINT"
echo ""
echo "  VOICE CHANNEL:"
echo "    Lex Bot ID:        $LEX_BOT_ID"
echo "    Lex Alias ID:      $LEX_ALIAS_ID"
echo ""
echo "  NEXT STEPS:"
echo "  1. Create Amazon Connect instance (manual step)"
echo "  2. Associate Lex bot ($LEX_BOT_ID) in Connect"
echo "  3. Import contact flow: src/connect/contact_flow.json"
echo "  4. Configure phone number in Connect"
echo "  5. Test chat via: wscat -c '$CHAT_WS_ENDPOINT'"
echo "========================================================"
