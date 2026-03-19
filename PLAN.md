# CCAS-AWS: Banking AI Customer Care — Architecture Plan

## Project Overview

A **multi-turn conversational agentic system** for a banking company that supports both **voice (call)** and **chat** channels, powered by **Amazon Bedrock** (Nova Sonic + Claude Sonnet) with minimal latency on AWS-only infrastructure.

---

## Architecture Overview

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        CUSTOMER CHANNELS                                     │
├───────────────────────────┬─────────────────────────────────────────────────┤
│        VOICE / CALL        │                   CHAT                          │
│                            │                                                 │
│  Customer Phone Call       │  Web / Mobile Chat Widget                      │
│        │                   │          │                                      │
│   Amazon Connect           │   API Gateway (WebSocket)                       │
│   (PSTN → Cloud)           │          │                                      │
│        │                   │   Lambda (WebSocket Handler)                    │
│   Amazon Lex V2 Bot        │          │                                      │
│   (Intent Routing)         │          └──────────────┐                       │
│        │                   │                          │                      │
└────────┼───────────────────┴──────────────────────────┼──────────────────────┘
         │                                              │
         ▼                                              ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     BEDROCK AGENT ORCHESTRATION LAYER                        │
│                                                                             │
│   Amazon Bedrock Agent                                                      │
│   ├── Orchestration Model: Claude Sonnet (amazon.nova-pro-v1:0 alt)         │
│   ├── Action Groups (Lambda):                                                │
│   │   ├── account-services  (balance, statements, account info)             │
│   │   ├── card-services     (lock/unlock, report lost, limits)              │
│   │   ├── transaction-services (history, disputes, transfers)               │
│   │   ├── loan-services     (rates, eligibility, application status)        │
│   │   └── authentication    (identity verification, OTP)                    │
│   └── Knowledge Base: Bedrock KB (OpenSearch Serverless)                    │
│       ├── Banking Products & Rates                                           │
│       ├── FAQs & Policies                                                   │
│       └── Branch/ATM Info                                                   │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
         │                          │                          │
         ▼                          ▼                          ▼
┌──────────────┐        ┌─────────────────────┐    ┌──────────────────────┐
│  Nova Sonic  │        │    DynamoDB         │    │    S3 Buckets        │
│  (Voice STT  │        │  (Session State     │    │  - KB Documents      │
│   + TTS)     │        │   + Conv History)   │    │  - Audio Streams     │
│  Bidirect.   │        │                     │    │  - Call Recordings   │
│  Streaming   │        └─────────────────────┘    └──────────────────────┘
└──────────────┘
```

---

## AWS Services Used

| Service | Purpose |
|---|---|
| **Amazon Bedrock Agent** | Orchestrates multi-turn conversations, routes to action groups + KB |
| **Amazon Nova Sonic** | Real-time speech-to-speech for voice calls (minimal latency) |
| **Claude Sonnet 4.6** | Bedrock Agent orchestration model for reasoning |
| **Bedrock Knowledge Base** | RAG over banking documents (OpenSearch Serverless) |
| **Amazon Connect** | Cloud contact center for PSTN voice calls |
| **Amazon Lex V2** | Intent routing between Connect and Bedrock Agent |
| **API Gateway (WebSocket)** | Persistent chat connections |
| **AWS Lambda** | Action groups, WebSocket handler, Connect integration |
| **Amazon DynamoDB** | Session state, conversation history |
| **Amazon S3** | KB documents, audio files |
| **OpenSearch Serverless** | Vector store for Bedrock Knowledge Base |
| **Amazon CloudWatch** | Logging, metrics, alarms |
| **AWS IAM** | Fine-grained access control |
| **AWS CloudFormation** | Infrastructure as Code deployment |

---

## Latency Optimization Strategy

1. **Nova Sonic bidirectional streaming** — eliminates STT → LLM → TTS chain latency
2. **Bedrock Agent streaming responses** — first token delivered immediately
3. **Lambda Provisioned Concurrency** — eliminates cold starts on critical functions
4. **DynamoDB for session state** — sub-millisecond lookups vs. S3
5. **Same-region deployment** — all services in same AWS region
6. **WebSocket API** — persistent connections avoid HTTP overhead for chat
7. **OpenSearch Serverless with HYBRID search** — fast semantic + keyword retrieval

---

## Banking Action Groups

### 1. Account Services
- `get_account_balance(account_type, account_id)` — Real-time balance
- `get_account_details(account_id)` — Account info, status, type
- `get_account_statement(account_id, months)` — Mini statement

### 2. Card Services
- `lock_card(card_id)` — Lock debit/credit card
- `unlock_card(card_id)` — Unlock card
- `report_lost_stolen(card_id, card_type)` — Report and block
- `get_card_limit(card_id)` — View spending limits
- `request_card_replacement(card_id, reason)` — Request new card

### 3. Transaction Services
- `get_transaction_history(account_id, count)` — Recent transactions
- `dispute_transaction(transaction_id, reason)` — File dispute
- `initiate_transfer(from_account, to_account, amount)` — Fund transfer
- `get_transfer_status(transfer_id)` — Check transfer status

### 4. Loan Services
- `get_loan_rates(loan_type)` — Current interest rates
- `check_loan_eligibility(income, credit_score, loan_amount)` — Eligibility
- `get_loan_status(loan_id)` — Existing loan application status
- `get_emi_details(loan_id)` — EMI schedule and next due

### 5. Authentication
- `verify_customer(customer_id, dob, last4_ssn)` — Identity verification
- `send_otp(mobile_number)` — Send OTP for high-security actions
- `verify_otp(mobile_number, otp)` — Verify OTP

---

## Knowledge Base Content

- **Banking Products**: Savings accounts, checking accounts, credit cards, personal loans, mortgages, FDs
- **Rate Sheets**: Current interest rates, APR, fees
- **Policies**: Overdraft policy, dispute resolution, account closure process
- **FAQs**: Top 50 banking questions and answers
- **Branch/ATM Info**: Locations, hours, services

---

## Voice Call Flow

```
1. Customer calls → Amazon Connect receives PSTN call
2. Connect plays greeting → "Welcome to SecureBank. How can I help?"
3. Connect Bot Integration → Amazon Lex V2 (intent detection)
4. Lex routes to Lambda → Invokes Bedrock Agent
5. Bedrock Agent → Nova Sonic for speech streaming
6. Nova Sonic bidirectional stream → real-time response audio
7. Multi-turn: Connect maintains session until customer says goodbye
8. Optional: Escalate to human agent via SpeakToAgent intent
```

## Chat Flow

```
1. Customer opens chat widget → WebSocket connect to API Gateway
2. API Gateway → Lambda (connect handler) → stores session in DynamoDB
3. Customer sends message → WebSocket → Lambda (message handler)
4. Lambda → Bedrock Agent (InvokeAgent with sessionId)
5. Bedrock Agent → KB retrieval + Action Group execution
6. Streaming response → Lambda → WebSocket → Customer UI
7. Session persists across multiple turns via sessionId
8. Disconnect → DynamoDB session cleanup
```

---

## Deployment Architecture (CloudFormation Stacks)

| Stack | File | Description |
|---|---|---|
| **Foundation** | `foundation.yaml` | S3 buckets, IAM roles, DynamoDB |
| **Knowledge Base** | `bedrock-kb.yaml` | OpenSearch Serverless + Bedrock KB |
| **Bedrock Agent** | `bedrock-agent.yaml` | Agent + Action Groups + Lambda |
| **Voice (Connect)** | `connect-voice.yaml` | Connect + Lex + Nova Sonic Lambda |
| **Chat (WebSocket)** | `chat-api.yaml` | API Gateway WebSocket + Lambda |
| **Main (Nested)** | `main.yaml` | Master stack, deploys all above |

---

## Security Design

- Customer authentication required before sensitive actions (balance, transfers)
- OTP verification for high-risk operations (transfers > $500, card operations)
- All data encrypted at rest (KMS) and in transit (TLS 1.3)
- PII redaction in logs (Comprehend)
- Bedrock Guardrails for response safety
- IAM least-privilege roles per Lambda function
