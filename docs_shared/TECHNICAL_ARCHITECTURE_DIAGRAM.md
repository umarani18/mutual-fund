# Finchat Technical Architecture Diagram

This diagram is based on the current repository structure in:

- `frontend/`
- `backend_aws/`
- `backend_infra/`

It separates the platform into clear engines and supporting layers: orchestration, logic engine, analytics engine, formula library, storage, and external providers.

## 1. System Architecture

```mermaid
flowchart LR
    U[Users]

    subgraph FE[Frontend Layer - Next.js / React]
        FE1[Assistant UI<br/>chat, compare, screener, details]
        FE2[Auth UI<br/>login, signup, session state]
        FE3[API Client<br/>frontend/lib/api.js]
    end

    subgraph AWS[AWS Edge / Runtime]
        AGW[API Gateway]
        LMB[Lambda Runtime<br/>Mangum + FastAPI]
        CRON[Scheduled Sync Lambda<br/>cron_handler.py]
    end

    subgraph API[Backend API & Service Layer]
        MAIN[main.py<br/>REST endpoints]
        AUTHS[AuthService]
        CHATS[ChatService]
        AMFI[AmfiService]
        ANS[AnalyticsService]
        RAGS[RAGService]
    end

    subgraph ORCH[Logic Engine / Orchestration Layer]
        AGENT[MutualFundAgent]
        INTENT[Intent Parsing<br/>LLM + keyword + regex]
        COMP[Compliance Engine<br/>MFComplianceEnforcement]
        RECO[Recommendation Flow<br/>filter, rank, response assembly]
    end

    subgraph ANALYTICS[Analytics Engine]
        SCR[Screening Engine<br/>rule_parser + filter_engine + query_executor]
        CMP[Comparison Engine<br/>comparison_service]
        ROLL[Rolling Return Engine<br/>rolling_engine]
        BENCH[Benchmark Engine<br/>outperformance_engine + index_data_service]
    end

    subgraph FORMULA[Formula Library]
        DET[DeterministicFormulas<br/>CAGR, alpha, beta, Sharpe,<br/>drawdown, downside risk,<br/>benchmark mapping, baselines]
    end

    subgraph DATA[Persistence / Data Layer]
        D1[DynamoDB<br/>mfAmfiNav]
        D2[DynamoDB<br/>mfChatHistory]
        D3[DynamoDB<br/>FinChatUsers / user profile table]
    end

    subgraph EXT[External Providers]
        COG[AWS Cognito]
        MFAPI[MFAPI<br/>historical NAV / metadata]
        AMFISRC[AMFI Source<br/>daily fund universe]
        GROQ[Groq LLM]
        PINE[Pinecone]
        HF[Hugging Face Embeddings]
        IDX[Benchmark / Index Data Source]
    end

    U --> FE1
    U --> FE2
    FE1 --> FE3
    FE2 --> FE3
    FE3 --> AGW
    AGW --> LMB
    LMB --> MAIN

    MAIN --> AUTHS
    MAIN --> CHATS
    MAIN --> AMFI
    MAIN --> ANS
    MAIN --> AGENT
    MAIN --> RAGS

    AGENT --> INTENT
    AGENT --> COMP
    AGENT --> RECO
    AGENT --> ANS
    RECO --> DET
    COMP --> DET

    ANS --> SCR
    ANS --> CMP
    ANS --> ROLL
    ANS --> BENCH

    SCR --> DET
    CMP --> DET
    ROLL --> DET
    BENCH --> DET

    AMFI --> D1
    CHATS --> D2
    AUTHS --> D3

    AUTHS --> COG
    AMFI --> MFAPI
    CRON --> AMFISRC
    CRON --> D1
    RAGS --> PINE
    RAGS --> HF
    AGENT --> GROQ
    BENCH --> IDX

    AMFI --> D1
    ANS --> AMFI
    AGENT --> AMFI
```

## 2. Functional Layer View

```mermaid
flowchart TB
    subgraph Presentation[Presentation Layer]
        P1[Assistant Page]
        P2[Compare Page]
        P3[Screener Page]
        P4[Fund Details Page]
        P5[Login / Signup]
    end

    subgraph Interface[API Interface Layer]
        I1[/api/v1/suggest]
        I2[/api/v1/analytics/compare]
        I3[/api/v1/analytics/screen]
        I4[/api/v1/analytics/rolling-return]
        I5[/api/v1/analytics/benchmark-outperformance]
        I6[/api/v1/fund-metrics]
        I7[/api/v1/chats]
        I8[/api/v1/auth/*]
    end

    subgraph Logic[Logic Engine]
        L1[Prompt understanding]
        L2[Compliance gating]
        L3[Recommendation orchestration]
        L4[Chat response assembly]
    end

    subgraph Analytics[Analytics Engine]
        A1[Screening]
        A2[Comparison]
        A3[Rolling analytics]
        A4[Benchmark analytics]
    end

    subgraph FormulaLib[Formula Library]
        F1[Deterministic financial math]
        F2[Risk / return formulas]
        F3[Category / benchmark mapping]
    end

    subgraph DataServices[Data & AI Services]
        S1[Fund master + NAV store]
        S2[Chat history store]
        S3[User profile store]
        S4[Cognito]
        S5[Groq]
        S6[Pinecone + HF]
        S7[MFAPI / AMFI / Benchmark feeds]
    end

    Presentation --> Interface
    I1 --> Logic
    I2 --> Analytics
    I3 --> Analytics
    I4 --> Analytics
    I5 --> Analytics
    I6 --> DataServices
    I7 --> DataServices
    I8 --> DataServices

    Logic --> Analytics
    Logic --> FormulaLib
    Logic --> DataServices
    Analytics --> FormulaLib
    Analytics --> DataServices
```

## 3. Request Flow Example

```mermaid
sequenceDiagram
    participant User
    participant UI as Next.js Frontend
    participant API as FastAPI on Lambda
    participant Agent as MutualFundAgent
    participant Compliance as Compliance Engine
    participant Analytics as AnalyticsService
    participant Formula as DeterministicFormulas
    participant Data as DynamoDB / MFAPI
    participant LLM as Groq / RAG

    User->>UI: Ask for fund research or screening
    UI->>API: POST request with JWT
    API->>API: Validate token

    alt Chat / recommendation flow
        API->>Agent: get_response()
        Agent->>Compliance: advisory + policy checks
        Agent->>LLM: intent extraction / explanation
        Agent->>Data: load fund universe / NAV history
        Agent->>Analytics: optional screening / analytics calls
        Analytics->>Formula: calculate metrics
        Agent->>Formula: rank / suitability / metric enrichment
        Agent-->>API: chat text + recommendation payload
    else Direct analytics flow
        API->>Analytics: compare / screen / rolling / benchmark
        Analytics->>Data: fetch fund and benchmark data
        Analytics->>Formula: deterministic calculations
        Analytics-->>API: analytics response
    end

    API->>Data: save chat history if chat_id exists
    API-->>UI: JSON response
    UI-->>User: cards, tables, charts, chat output
```

## 4. Suggested Box Labels For Presentation

If you want to redraw this in PowerPoint, Figma, or draw.io, use these top-level blocks:

1. Client Applications
2. Web Frontend
3. API Gateway
4. Lambda API Layer
5. Logic Engine
6. Analytics Engine
7. Formula Library
8. Authentication Services
9. Data Storage
10. External Market / AI Providers
11. Scheduled Data Sync Pipeline

