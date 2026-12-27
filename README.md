# CCAS-AWS: voice and chat banking assistant on Amazon Bedrock

[![ci](https://github.com/pk210495/ccas-aws-banking-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/pk210495/ccas-aws-banking-ai/actions/workflows/ci.yml)

A reference architecture for a bank's customer-care assistant that serves **phone calls** (Amazon Connect, Lex V2, Nova Sonic speech-to-speech) and **web chat** (API Gateway WebSocket) through one **Bedrock Agent** with action groups, a RAG knowledge base and guardrails. Everything is CloudFormation, so the whole stack deploys with one script.

## Architecture

```mermaid
flowchart LR
  subgraph Voice
    PH[Phone call] --> CN[Amazon Connect] --> LX[Lex V2] --> CI[Lambda: Connect bridge]
    CN -.speech-to-speech.-> NS[Lambda: Nova Sonic handler]
  end
  subgraph Chat
    WB[Web chat] --> WS[API Gateway WebSocket] --> MH[Lambda: message handler]
  end
  CI --> AG
  NS --> AG
  MH --> AG
  AG[Bedrock Agent<br/>Claude orchestration + guardrails] --> AC[Lambda: action groups<br/>accounts, cards, transfers, loans, OTP]
  AG --> KB[Bedrock Knowledge Base<br/>OpenSearch Serverless, hybrid search]
  AC --> DB[(DynamoDB<br/>sessions + customers)]
  KB --> S3[(S3: products, FAQs, policies)]
```

| Layer | Where | What it does |
|---|---|---|
| Foundation | [infrastructure/foundation.yaml](infrastructure/foundation.yaml) | KMS, S3, DynamoDB, least-privilege IAM roles |
| Knowledge base | [infrastructure/bedrock-kb.yaml](infrastructure/bedrock-kb.yaml) | OpenSearch Serverless vector index, Bedrock KB over the `content/` documents |
| Agent | [infrastructure/bedrock-agent.yaml](infrastructure/bedrock-agent.yaml) | Bedrock Agent, five action groups, guardrail with PII anonymising and prompt-attack filters |
| Voice | [infrastructure/connect-voice.yaml](infrastructure/connect-voice.yaml), [src/connect](src/connect) | Connect contact flow, Lex V2 bot, Nova Sonic handler |
| Chat | [infrastructure/chat-api.yaml](infrastructure/chat-api.yaml) | WebSocket API, connection tracking, p95 latency alarm |
| Actions | [src/lambda/action-groups/banking_actions.py](src/lambda/action-groups/banking_actions.py) | Balance, statements, card lock and replacement, disputes, transfers, loan eligibility, identity and OTP |

## Security decisions

- **Step-up authentication for risky actions.** Unlocking a card or transferring more than $500 requires a verified one-time password; the agent cannot skip it.
- **OTPs are handled like secrets.** Generated with `secrets`, compared in constant time, never logged, expire after 5 minutes, and are discarded after 3 wrong tries.
- **Guardrails on both directions.** Card numbers and social security numbers are anonymised, CVVs, PINs and passwords are blocked, and prompt-attack detection runs on input.
- **Encryption and least privilege.** Customer data is encrypted with a customer-managed KMS key; each Lambda gets only the actions it needs.

## Latency decisions

Nova Sonic does speech-to-speech in one model call instead of a speech-to-text, LLM, text-to-speech chain; agent responses stream; session state is in DynamoDB; and the chat stays on one WebSocket connection. A CloudWatch alarm fires when the chat handler's p95 duration exceeds 8 seconds.

## What is tested

- **19 unit tests** for the action groups (no AWS account needed), including the OTP rules above: `python -m pytest -q`.
- **CloudFormation lint**: all six templates pass `cfn-lint` with no errors. In December 2026 this check found and fixed four template errors: a duplicated `Parameters` block, two guardrail PII types with invalid names, an unsupported knowledge-base retrieval setting on the agent, and a percentile set as `Statistic` instead of `ExtendedStatistic`.

## Status and limitations

- **Not load-tested and not verified end to end in an AWS account.** The latency design above is the intended behaviour, not a measurement.
- Customer data in the action groups is an in-memory mock (`MOCK_CUSTOMERS`) and the OTP store is in memory; production would use DynamoDB and send the code by SMS.
- "SecureBank" and all products, rates and customers in `content/` are fictional.
- `cfn-lint` warns that `AWS::Bedrock::Agent` has been in maintenance mode since mid-2026; a new build would move to its successor.

## Deploy

```bash
./scripts/package-lambdas.sh
./scripts/deploy.sh us-east-1 ccas-banking dev
./scripts/test-chat.sh
```

The design notes are in [PLAN.md](PLAN.md).

MIT License.
