# TODO List — CCAS-AWS Banking AI Customer Care

## Phase 1: Foundation Infrastructure ✅
- [x] Create project structure
- [x] Write PLAN.md
- [x] `infrastructure/foundation.yaml` — S3, DynamoDB, IAM, KMS
- [x] `infrastructure/bedrock-kb.yaml` — OpenSearch Serverless + Bedrock KB
- [x] `infrastructure/bedrock-agent.yaml` — Bedrock Agent + Action Groups + Guardrails
- [x] `infrastructure/connect-voice.yaml` — Connect + Lex V2 + Nova Sonic Lambda
- [x] `infrastructure/chat-api.yaml` — API Gateway WebSocket + Lambda
- [x] `infrastructure/main.yaml` — Master nested stack

## Phase 2: Knowledge Base Content ✅
- [x] `content/banking-products.md` — All products, rates, features
- [x] `content/banking-faqs.md` — 50+ FAQs
- [x] `content/banking-policies.md` — Policies and procedures

## Phase 3: Lambda — Action Groups ✅
- [x] `src/lambda/action-groups/banking_actions.py` — All 5 action groups implemented
  - AccountServices: balance, details, mini-statement
  - CardServices: lock, unlock, report lost/stolen, replacement
  - TransactionServices: history, dispute, transfer (with OTP guard)
  - LoanServices: rates, eligibility, status
  - Authentication: verify identity, send OTP, verify OTP

## Phase 4: Lambda — Nova Sonic Voice Handler ✅
- [x] `src/lambda/nova-sonic-handler/handler.py` — Bidirectional streaming handler
  - Connect/disconnect lifecycle
  - Audio turn handling with Nova Sonic
  - Text turn fallback
  - Bedrock Agent integration for banking ops

## Phase 5: Lambda — Chat WebSocket ✅
- [x] `src/lambda/chat-websocket/connect.py` — $connect handler
- [x] `src/lambda/chat-websocket/disconnect.py` — $disconnect handler
- [x] `src/lambda/chat-websocket/message.py` — Message handler with streaming

## Phase 6: Amazon Connect & Lex ✅
- [x] `src/connect/contact_flow.json` — Banking contact flow
- [x] `src/lambda/connect-integration/handler.py` — Lex → Bedrock Agent bridge
- [x] `infrastructure/connect-voice.yaml` — Lex V2 bot with 9 banking intents

## Phase 7: Tests ✅
- [x] `tests/test_actions.py` — 18 unit tests, all passing

## Phase 8: Deployment Scripts ✅
- [x] `scripts/deploy.sh` — Full deployment in order
- [x] `scripts/package-lambdas.sh` — Lambda packaging + S3 upload
- [x] `scripts/test-chat.sh` — Chat/action group tests

## DEPLOYMENT CHECKLIST (Manual Steps After Running deploy.sh)
- [ ] Create Amazon Connect instance in AWS Console
- [ ] Associate Lex bot (output from deploy.sh) with Connect instance
- [ ] Import contact flow: `src/connect/contact_flow.json`
- [ ] Assign phone number in Connect
- [ ] Enable Bedrock model access: Nova Sonic, Claude Sonnet, Titan Embeddings
- [ ] Trigger KB ingestion: `aws bedrock-agent start-ingestion-job`
- [ ] Test voice by calling assigned phone number
- [ ] Test chat: `wscat -c <WebSocketEndpoint>`
