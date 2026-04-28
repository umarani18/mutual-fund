# FinChat AI Architecture Documentation

## 📋 Table of Contents
1. [System Overview](#system-overview)
2. [End-to-End Flow Diagram](#end-to-end-flow-diagram)
3. [Component Architecture](#component-architecture)
4. [Data Flow](#data-flow)
5. [AI Agent Pipeline](#ai-agent-pipeline)
6. [RAG System](#rag-system)
7. [Technology Stack](#technology-stack)

---

## 🎯 System Overview

FinChat is an AI-powered mutual fund recommendation system that combines:
- **Conversational AI** (Groq LLM - Llama 4 Maverick)
- **RAG (Retrieval-Augmented Generation)** for knowledge-based responses
- **Deterministic Financial Calculations** for metrics
- **Real-time AMFI Data Integration** for fund universe

## 🖼️ Website Architecture Image

![Finchat Website Architecture](docs_shared/finchat_website_architecture.svg)

### Extra Features Included In The Website Architecture

- **Authentication Flow** via AWS Cognito, JWT validation, login, signup, and user profile persistence
- **Chat History Management** with create chat, load chat, delete chat, and session-based storage
- **Assistant Experience** with recommendation cards, fund detail modals, and conversational response assembly
- **Fund Details Experience** with charts, benchmark widgets, rolling return widgets, and metrics panels
- **Analytics Modules** for screening, comparison, rolling return analysis, benchmark outperformance, and peer comparison
- **Logic Engine Features** including intent parsing, compliance gating, recommendation ranking, scoring, deduplication, and batch semantic analysis
- **RAG Features** using Hugging Face embeddings, Pinecone retrieval, and Groq answer generation
- **Formula Library Coverage** for CAGR, Sharpe, Sortino, Alpha, Beta, Drawdown, rolling return, risk bands, baseline calculators, and category mapping
- **Data Layer Coverage** for fund master records, computed metrics, chat sessions, and user profile storage
- **Scheduled Data Pipeline** for AMFI sync, benchmark/index support, and backend refresh orchestration

---

## 🔄 End-to-End Flow Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         USER INTERACTION LAYER                               │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
                        ┌─────────────────────────┐
                        │   User enters prompt    │
                        │  "Suggest safe funds    │
                        │   for retirement"       │
                        └───────────┬─────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           FRONTEND LAYER                                     │
│  ┌────────────────────────────────────────────────────────────────────┐    │
│  │  Next.js App (React)                                                │    │
│  │  - Chat Interface (/assistant/page.js)                              │    │
│  │  - API Client (lib/api.js) → baseUrl = API_URL env var              │    │
│  └────────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    │ HTTP POST /api/v1/suggest
                                    │ Authorization: Bearer <JWT>
                                    │ Body: { prompt, chat_id, compliance_modules }
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          BACKEND API LAYER (AWS Lambda)                      │
│  ┌────────────────────────────────────────────────────────────────────┐    │
│  │  FastAPI Server (main.py)                                           │    │
│  │  - Mangum adapter for Lambda ASGI                                   │    │
│  │  - /api/v1/suggest → get_suggestions()                              │    │
│  │  - /predict (alias for Lambda compatibility)                        │    │
│  │  - /api/v1/fund-metrics/{code} → get_fund_metrics()                 │    │
│  │  - JWT Authentication via get_current_user() dependency             │    │
│  │  - CORS Middleware (allow_origins=["*"])                             │    │
│  └────────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    │ Lazy init: AmfiService(), MutualFundAgent(), ChatService()
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         CHAT SERVICE LAYER                                   │
│  ┌────────────────────────────────────────────────────────────────────┐    │
│  │  get_suggestions() in main.py:                                      │    │
│  │  1. mf_agent.get_response(prompt, manual_modules)                   │    │
│  │  2. If chat_id provided:                                            │    │
│  │     - chat_service.add_message(user_id, timestamp, user_msg)        │    │
│  │     - chat_service.add_message(user_id, timestamp, assistant_msg)   │    │
│  │  3. Return SuggestionResponse with recommendations + chat_text      │    │
│  └────────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                        AI AGENT ORCHESTRATION                                │
│                    MutualFundAgent (agents/mf_agent.py)                      │
│                    get_response() → Extract → Filter → Rank → Display       │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    │
                    ┌───────────────┴───────────────────────┐
                    │                                       │
                    │         STEP 1: INTENT PARSING        │
                    │  _parse_user_intent() — 3 Layers:     │
                    │  ┌─────────────────────────────────┐  │
                    │  │ Layer 1: LLM JSON Extraction    │  │
                    │  │  → Groq API (temp=0.1)          │  │
                    │  │  → Returns 25+ intent fields    │  │
                    │  │  → (fundtype, risktype, min_cagr,│  │
                    │  │     need-rec, plan_type, etc.)   │  │
                    │  ├─────────────────────────────────┤  │
                    │  │ Layer 2: Keyword Fallback       │  │
                    │  │  → strict_rec: suggest, top...  │  │
                    │  │  → info: compare, what is...    │  │
                    │  │  → Short query (<4 words) guard │  │
                    │  ├─────────────────────────────────┤  │
                    │  │ Layer 3: Regex Safety Net       │  │
                    │  │  → NAV range, CAGR %, Sharpe    │  │
                    │  │  → Year-specific: 5Y CAGR > 12% │  │
                    │  │  → % Normalization (8→0.08)     │  │
                    │  └─────────────────────────────────┘  │
                    └───────────────┬───────────────────────┘
                                    │
                    ┌───────────────┴───────────────┐
                    │                               │
                    ▼                               ▼
        ┌───────────────────────┐       ┌──────────────────────┐
        │  intent['need-rec']   │       │  intent['need-rec']  │
        │  == True              │       │  == False             │
        └───────────┬───────────┘       └──────────┬───────────┘
                    │                               │
                    ▼                               ▼
  ┌─────────────────────────────┐    ┌──────────────────────────────┐
  │   RECOMMENDATION PATH      │    │   CHAT-ONLY PATH             │
  │                             │    │                              │
  │ STEP 2: FETCH FUND UNIVERSE│    │ STEP A: RAG QUERY            │
  │ _get_amfi_funds(15000)     │    │ rag_service.query_knowledge()│
  │ → DynamoDB Scan            │    │ → HF Embedding (1024-dim)    │
  │                             │    │ → Pinecone Top-K=3 search   │
  │ STEP 3: FILTER FUNDS       │    │ → Cosine similarity match   │
  │ _filter_funds() — 3 Phases:│    │                              │
  │ ┌─────────────────────────┐ │    │ STEP B: LLM REPLY           │
  │ │ Phase 1: String Match   │ │    │ → Groq API + RAG context    │
  │ │ → Category + Risk       │ │    │ → 6-8 analytical sentences  │
  │ │ → Expanded search terms │ │    │ → Compliance sanitization   │
  │ │ → _get_fund_risk_level()│ │    │ → Prepend disclaimer        │
  │ ├─────────────────────────┤ │    └──────────────────────────────┘
  │ │ Phase 2: NumPy Vectors  │ │
  │ │ → 14+ metric filters    │ │
  │ │ → min_cagr, min_sharpe  │ │
  │ │ → max_drawdown, etc.    │ │
  │ │ → Age validation        │ │
  │ ├─────────────────────────┤ │
  │ │ Phase 3: Compliance     │ │
  │ │ → Active status check   │ │
  │ │ → Category purity       │ │
  │ │ → Plan standardization  │ │
  │ └─────────────────────────┘ │
  │                             │
  │ STEP 4: RANK & SELECT      │
  │ _rank_and_select_funds()   │
  │ → Build metrics_dict       │
  │   (DynamoDB pre-synced     │
  │    OR live compute via     │
  │    asyncio.gather)         │
  │ → Redundant safety filters │
  │   (is not None checks)    │
  │ → Suitability scoring:     │
  │   ┌───────────────────┐    │
  │   │ 50 base points    │    │
  │   │ +20 category match│    │
  │   │ +20 risk match    │    │
  │   │ +20 performance   │    │
  │   │ = 0-100 score     │    │
  │   └───────────────────┘    │
  │                             │
  │ STEP 5: BATCH LLM ANALYSIS │
  │ _generate_batch_semantic_  │
  │  analysis()                │
  │ → Single LLM call for ALL  │
  │   selected funds           │
  │ → Returns per-fund:        │
  │   reason, explanation,     │
  │   highlights               │
  │ → Compliance-sanitized     │
  │                             │
  │ STEP 6: CONVERSATIONAL     │
  │  REPLY                     │
  │ _generate_conversational_  │
  │  reply(has_recs=True)      │
  │ → 1-sentence summary       │
  │ → Compliance disclaimer    │
  └──────────────┬──────────────┘
                 │
                 └──────────────┬───────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         RESPONSE ASSEMBLY                                    │
│  SuggestionResponse {                                                        │
│    status: "success",                                                        │
│    chat_response: "**disclaimer** + LLM text",                               │
│    recommendations: [MutualFundRecommendation × 0-5] {                       │
│      rank, fund_name, fund_code, category,                                   │
│      reason (sanitized), explanation (sanitized),                            │
│      key_highlights: ["Data-Verified", ...],                                 │
│      metrics: { nav, return_1y..10y, cagr, sharpe, sortino,                  │
│                 std_dev, alpha, beta, max_drawdown, downside_risk,            │
│                 rolling_return_1y_avg, calendar_returns, monthly_returns },   │
│      risk_level, suitability_score (0-100),                                  │
│      nav_date, url: "/assistant/{code}/details"                              │
│    },                                                                        │
│    timestamp: ISO datetime,                                                  │
│    educational_note: "AI-powered educational tool. Not financial advice.",    │
│    total_recommendations: int                                                │
│  }                                                                           │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         STORAGE & PERSISTENCE                                │
│  DynamoDB Tables:                                                            │
│  - mfAmfiNav: Fund master data + pre-computed metrics (PK: scheme_code)      │
│  - finchat-conversations: Chat history per user (PK: user_id, SK: timestamp) │
│  - finchat-users: User profiles + hashed passwords                           │
│                                                                              │
│  Chat History Storage (if chat_id provided):                                 │
│  → chat_service.add_message(user_id, timestamp, user_msg)                    │
│  → chat_service.add_message(user_id, timestamp, assistant_msg + recs)        │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         FRONTEND RENDERING                                   │
│  - Chat message bubble with markdown rendering                               │
│  - Recommendation cards with metrics (return_1y, cagr, sharpe, etc.)         │
│  - Fund Details Page with SVG NAV history chart                              │
│  - Fund Comparison page (side-by-side with time range selector)              │
│  - Action buttons (Compare, View Details → /assistant/{code}/details)        │
│  - Framer Motion animations for card transitions                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 🏗️ Component Architecture

### 1. **Frontend (Next.js + React)**
```
frontend/
├── app/
│   ├── assistant/
│   │   ├── page.js              # Main chat interface
│   │   ├── compare/page.js      # Fund comparison view
│   │   └── [code]/details/      # Fund details page
│   ├── login/page.js
│   └── signup/page.js
├── components/
│   └── ui/                      # Shadcn UI components
├── context/
│   ├── AuthContext.js           # Authentication state
│   ├── SidebarContext.js        # UI state
│   └── ThemeContext.js          # Theme management
└── lib/
    └── api.js                   # API client functions
```

### 2. **Backend (FastAPI + Python)**
```
backend_aws/
├── main.py                      # FastAPI app entry
├── agents/
│   └── mf_agent.py             # AI orchestration logic
├── services/
│   ├── chat_service.py         # Chat management
│   ├── mf_service.py           # Fund data operations
│   ├── amfi_service.py         # AMFI data sync
│   ├── rag_service.py          # RAG implementation
│   └── auth_service.py         # Authentication
├── models/
│   ├── chat.py                 # Chat data models
│   ├── recommendation.py       # Recommendation models
│   └── user.py                 # User models
└── utils/
    └── deterministic_formulas.py  # Financial calculations
```

---

## 📊 Data Flow

### Request Flow
```
User Input
    ↓
Frontend (Next.js)
    ↓ HTTP POST
FastAPI (/chat endpoint)
    ↓
ChatService.process_message()
    ↓
MutualFundAgent.get_response()
    ↓
┌─────────────────┬─────────────────┬─────────────────┐
│                 │                 │                 │
Intent Parsing   AMFI Data Fetch  RAG Context      LLM Call
(Groq LLM)       (SQLite/AMFI)    (Pinecone)       (Groq)
│                 │                 │                 │
└─────────────────┴─────────────────┴─────────────────┘
    ↓
Response Assembly
    ↓
DynamoDB Storage
    ↓
JSON Response
    ↓
Frontend Rendering
```

### Data Sources
```
┌─────────────────────────────────────────────────────────────┐
│                     DATA SOURCES                             │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  1. AMFI (Association of Mutual Funds in India)             │
│     - Daily NAV data (15,000+ funds)                         │
│     - Fund master data                                       │
│     - Historical NAV timeseries                              │
│     - Synced daily to local SQLite                           │
│                                                              │
│  2. Pinecone Vector Database                                 │
│     - Mutual fund knowledge base                             │
│     - Financial concepts & definitions                       │
│     - Investment strategies                                  │
│     - Embeddings: BAAI/bge-large-en-v1.5 (1024 dim)         │
│                                                              │
│  3. DynamoDB (AWS)                                           │
│     - User profiles                                          │
│     - Conversation history                                   │
│     - Saved recommendations                                  │
│     - User preferences                                       │
│                                                              │
│  4. Groq LLM API                                             │
│     - Model: meta-llama/llama-4-maverick-17b-128e-instruct  │
│     - Intent classification                                  │
│     - Recommendation generation                              │
│     - Conversational responses                               │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 🤖 AI Agent Pipeline

### Intent Classification
```python
# Step 1: LLM-based Intent Parsing
Input: "Suggest safe funds for retirement"

LLM Prompt:
"""
Analyze the user's investment query: "Suggest safe funds for retirement"
Determine if they are asking for specific mutual fund recommendations...

Output ONLY in this strict format:
IS_RELATED: [true/false]
NEEDS_RECS: [true/false]
IS_QUANT: [true/false]
METRIC: [cagr/alpha/beta/sharpe/sortino/sd/drawdown/none]
RISK: [low/medium/high/any]
TIME: [short/medium/long-term/any]
TYPES: [equity,debt,hybrid,liquid,gilt or any]
GOAL: [brief description]
"""

LLM Output:
IS_RELATED: true
NEEDS_RECS: true
IS_QUANT: false
METRIC: none
RISK: low
TIME: long-term
TYPES: debt,hybrid
GOAL: retirement planning

# Step 2: Keyword Override Logic
- Check for strong recommendation keywords
- Detect educational patterns
- Auto-upgrade risk for growth/wealth queries
- Validate finance-related context

Final Intent:
{
  "is_related": true,
  "needs_recommendation": true,
  "is_quant": false,
  "risk_level": "low",
  "time_period": "long-term",
  "fund_types": ["debt", "hybrid"],
  "goal": "retirement planning"
}
```

### Fund Filtering (Ultra-Strict)
```python
# Step 1: Fetch AMFI Universe
all_funds = fetch_daily_nav()  # ~15,000 funds

# Step 2: Category Isolation
if user_types = ["debt", "hybrid"]:
    filtered = [f for f in all_funds if "debt" in f.category or "hybrid" in f.category]

# Step 3: Risk Isolation
if risk_level = "low":
    filtered = [f for f in filtered if get_fund_risk_level(f.category) == "low"]

# Step 4: Pool Limitation
filtered = filtered[:200]  # Limit for LLM processing

Result: ~50-200 strictly matching funds
```

### Recommendation Generation
```python
# Step 1: Prepare LLM Context
fund_list = """
- HDFC Liquid Fund (Code: 123456, Cat: Liquid)
- ICICI Prudential Debt Fund (Code: 234567, Cat: Debt)
...
"""

# Step 2: LLM Selection Prompt
prompt = f"""
Select EXACTLY 5 (five) of the BEST mutual funds from the provided list for: 
"Suggest safe funds for retirement"

STRICT CONTENT RULES:
1. QUANTITY: You must provide 5 distinct recommendations.
2. SIMPLE EXPLANATION: Write a single, very easy-to-understand explanation.
3. WHY SUGGESTED: Explain exactly how it solves their goal.

Options:
{fund_list}

Format EXACTLY for each of the 5 results:
FUND: [Full Name] | CODE: [Code]
EXPLANATION: [Simple, 2-sentence reason]
"""

# Step 3: Parse LLM Response
recommendations = parse_selections(llm_response, filtered_funds)

# Step 4: Enrich with Metrics
for rec in recommendations:
    rec.metrics = FundMetrics(nav=fund.nav)
    rec.risk_level = get_fund_risk_level(fund.category)
    rec.key_highlights = generate_highlights(fund.category)
    rec.url = f"/assistant/{fund.code}/details"

# Step 5: Deduplicate & Limit
final_recs = deduplicate(recommendations)[:5]
```

---

## 🔍 RAG System Architecture

### RAG Pipeline
```
┌─────────────────────────────────────────────────────────────┐
│                    RAG SYSTEM FLOW                           │
└─────────────────────────────────────────────────────────────┘

User Query: "What is SIP?"
    ↓
┌─────────────────────────────────────────────────────────────┐
│  STEP 1: EMBEDDING GENERATION                                │
│  ┌────────────────────────────────────────────────────┐     │
│  │  Hugging Face Inference API                        │     │
│  │  Model: BAAI/bge-large-en-v1.5                     │     │
│  │  Input: "What is SIP?"                             │     │
│  │  Output: [0.123, -0.456, ..., 0.789] (1024 dims)   │     │
│  └────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────────┐
│  STEP 2: VECTOR SEARCH                                       │
│  ┌────────────────────────────────────────────────────┐     │
│  │  Pinecone Vector Database                          │     │
│  │  - Index: finchat-knowledge                        │     │
│  │  - Metric: Cosine Similarity                       │     │
│  │  - Top K: 3 results                                │     │
│  │                                                     │     │
│  │  Query Vector → Similarity Search                  │     │
│  │                                                     │     │
│  │  Results:                                          │     │
│  │  1. "SIP (Systematic Investment Plan) is..." 0.92  │     │
│  │  2. "Benefits of SIP include..." 0.87              │     │
│  │  3. "How to start SIP..." 0.81                     │     │
│  └────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────────┐
│  STEP 3: CONTEXT ASSEMBLY                                    │
│  ┌────────────────────────────────────────────────────┐     │
│  │  Combine top 3 matches:                            │     │
│  │                                                     │     │
│  │  context = """                                     │     │
│  │  Topic: SIP                                        │     │
│  │  Content: SIP (Systematic Investment Plan) is...   │     │
│  │                                                     │     │
│  │  Topic: SIP Benefits                               │     │
│  │  Content: Benefits of SIP include...               │     │
│  │                                                     │     │
│  │  Topic: Starting SIP                               │     │
│  │  Content: How to start SIP...                      │     │
│  │  """                                               │     │
│  └────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────────┐
│  STEP 4: LLM GENERATION WITH CONTEXT                         │
│  ┌────────────────────────────────────────────────────┐     │
│  │  Groq LLM (Llama 4 Maverick)                       │     │
│  │                                                     │     │
│  │  Prompt:                                           │     │
│  │  """                                               │     │
│  │  You are a friendly Mutual Fund expert.           │     │
│  │  Provide a detailed answer to: "What is SIP?"      │     │
│  │                                                     │     │
│  │  Use the following internal knowledge:             │     │
│  │  {context}                                         │     │
│  │                                                     │     │
│  │  Write around 6-8 sentences...                     │     │
│  │  """                                               │     │
│  │                                                     │     │
│  │  Response: "SIP, or Systematic Investment Plan..." │     │
│  └────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────┘
    ↓
Final Response to User
```

### Knowledge Base Structure
```
Pinecone Index: finchat-knowledge
├── Vector ID: vec_0
│   ├── Embedding: [1024 dimensions]
│   └── Metadata:
│       └── text: "Topic: SIP\nContent: SIP is a method..."
├── Vector ID: vec_1
│   ├── Embedding: [1024 dimensions]
│   └── Metadata:
│       └── text: "Topic: NAV\nContent: Net Asset Value..."
├── Vector ID: vec_2
│   ├── Embedding: [1024 dimensions]
│   └── Metadata:
│       └── text: "Topic: Equity Funds\nContent: Equity funds..."
└── ... (100+ documents)
```

---

## 🛠️ Technology Stack

### Frontend
- **Framework**: Next.js 14 (App Router)
- **UI Library**: React 18
- **Styling**: Tailwind CSS + Shadcn UI
- **State Management**: React Context API
- **HTTP Client**: Fetch API
- **Animations**: Framer Motion

### Backend
- **API Framework**: FastAPI (Python 3.9+)
- **AI/LLM**: Groq API (Llama 4 Maverick 17B)
- **Vector DB**: Pinecone (Serverless)
- **Embeddings**: Hugging Face Inference API (BAAI/bge-large-en-v1.5)
- **Database**: 
  - DynamoDB (AWS) - User data, conversations
  - SQLite - Local AMFI data cache
- **Data Source**: AMFI India (Daily NAV sync)

### Infrastructure
- **Hosting**: AWS Lambda + API Gateway
- **CDN**: Vercel (Frontend)
- **IaC**: AWS CDK (Python)
- **Authentication**: JWT tokens
- **Environment**: Python dotenv

### AI Components
```
┌─────────────────────────────────────────────────────────────┐
│                    AI TECHNOLOGY STACK                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  1. LLM (Large Language Model)                               │
│     Provider: Groq                                           │
│     Model: meta-llama/llama-4-maverick-17b-128e-instruct    │
│     Use Cases:                                               │
│     - Intent classification                                  │
│     - Fund recommendation selection                          │
│     - Conversational responses                               │
│     - Educational content generation                         │
│                                                              │
│  2. Embedding Model                                          │
│     Provider: Hugging Face Inference API                     │
│     Model: BAAI/bge-large-en-v1.5                           │
│     Dimensions: 1024                                         │
│     Use Cases:                                               │
│     - Query embedding for RAG                                │
│     - Document embedding for knowledge base                  │
│                                                              │
│  3. Vector Database                                          │
│     Provider: Pinecone                                       │
│     Type: Serverless (AWS us-east-1)                        │
│     Metric: Cosine Similarity                                │
│     Use Cases:                                               │
│     - Semantic search for educational queries                │
│     - Context retrieval for RAG                              │
│                                                              │
│  4. Deterministic Calculations                               │
│     Library: Custom Python (utils/deterministic_formulas.py) │
│     Metrics:                                                 │
│     - CAGR (Compound Annual Growth Rate)                     │
│     - Standard Deviation (Volatility)                        │
│     - Sharpe Ratio (Risk-adjusted return)                    │
│     - Maximum Drawdown                                       │
│     - Alpha, Beta, Sortino Ratio                             │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 📈 Performance Optimizations

### 1. **Parallel Execution**
```python
# Fetch data and generate chat reply in parallel
all_funds_task = asyncio.create_task(self._get_amfi_funds(limit=10000))
chat_reply_task = asyncio.create_task(self._generate_conversational_reply(...))

all_funds = await all_funds_task
chat_text = await chat_reply_task
```

### 2. **Caching Strategy**
- **AMFI Data**: Daily sync to local SQLite (avoid repeated API calls)
- **Fund Universe**: In-memory cache for 24 hours
- **RAG Embeddings**: Pre-computed and stored in Pinecone

### 3. **Request Optimization**
- **LLM Token Limits**: 
  - Intent parsing: 150 tokens
  - Recommendations: 1000 tokens
  - Chat replies: 600 tokens
- **Fund Pool Limiting**: Max 200 funds sent to LLM
- **Top-K RAG**: Only retrieve top 3 most relevant documents

### 4. **Fast-Path Routing**
```python
# Greetings bypass all AI processing
if user_prompt in ['hi', 'hello', 'hey']:
    return immediate_greeting_response()

# Deterministic queries skip recommendation logic
if intent['is_quant']:
    return calculate_metric_directly()
```

---

## 🔐 Security & Privacy

### Authentication Flow
```
User Login
    ↓
POST /auth/login
    ↓
Validate credentials (DynamoDB)
    ↓
Generate JWT token
    ↓
Return token to frontend
    ↓
Store in localStorage
    ↓
Include in Authorization header for all requests
    ↓
Backend validates JWT on each request
```

### Data Privacy
- **User Data**: Encrypted at rest in DynamoDB
- **Conversations**: User-specific, isolated by user_id
- **API Keys**: Stored in environment variables, never exposed
- **CORS**: Restricted to frontend domain

---

## 📊 Monitoring & Logging

### Logging Levels
```python
logger.info("🤖 Processing: {user_prompt}")
logger.info("🧠 Detected Preferences: {intent}")
logger.info("📊 Fetched {len(all_funds)} funds total")
logger.info("🎯 Filtered to {len(filtered_funds)} candidates")
logger.info("✅ Generated {len(final_recs)} recommendations")
logger.error("❌ Error: {error_message}")
```

### Key Metrics Tracked
- Request latency (per endpoint)
- LLM API call duration
- Fund filtering efficiency
- RAG query performance
- Error rates by type
- User engagement (messages per session)

---

## 🚀 Deployment Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    PRODUCTION DEPLOYMENT                     │
└─────────────────────────────────────────────────────────────┘

Frontend (Vercel)
    ↓
CloudFront CDN
    ↓
API Gateway (AWS)
    ↓
Lambda Function (Python)
    ├── FastAPI App
    ├── AI Agent
    └── Services
    ↓
┌─────────────┬─────────────┬─────────────┬─────────────┐
│             │             │             │             │
DynamoDB    Groq API    Pinecone    AMFI India
(User Data)  (LLM)      (RAG)       (Fund Data)
```

### Environment Variables
```bash
# LLM
GROQ_API_KEY=gsk_...

# Vector DB
PINECONE_API_KEY=pcsk_...
PINECONE_INDEX_NAME=finchat-knowledge

# Embeddings
HF_TOKEN=hf_...

# Database
AWS_REGION=us-east-1
DYNAMODB_TABLE_USERS=finchat-users
DYNAMODB_TABLE_CONVERSATIONS=finchat-conversations
DYNAMODB_TABLE_RECOMMENDATIONS=finchat-recommendations

# Auth
JWT_SECRET=your_secret_key
JWT_ALGORITHM=HS256
```

---

## 🎯 Future Enhancements

1. **Multi-turn Conversation Context**
   - Maintain conversation state across multiple queries
   - Reference previous recommendations

2. **Portfolio Analysis**
   - Upload existing portfolio
   - Get rebalancing suggestions

3. **Real-time Market Data**
   - Live NAV updates
   - Market news integration

4. **Advanced RAG**
   - Multi-modal embeddings (charts, tables)
   - Hybrid search (keyword + semantic)

5. **Personalization**
   - User preference learning
   - Recommendation history analysis
   - Risk profile evolution

---

## 📝 API Reference

### Chat Endpoint
```http
POST /chat
Content-Type: application/json
Authorization: Bearer <jwt_token>

Request:
{
  "message": "Suggest safe funds for retirement",
  "user_id": "user123"
}

Response:
{
  "response": "Here are some excellent low-risk funds...",
  "recommendations": [
    {
      "rank": 1,
      "fund_name": "HDFC Liquid Fund",
      "fund_code": "123456",
      "category": "Liquid",
      "reason": "This fund offers...",
      "risk_level": "low",
      "metrics": {
        "nav": 3245.67
      },
      "key_highlights": ["Safe for 1 Year", "Quick Cash Access"],
      "url": "/assistant/123456/details"
    }
  ],
  "type": "recommendation"
}
```

---

## 📚 References

- **AMFI Data**: https://www.amfiindia.com/
- **Groq API**: https://groq.com/
- **Pinecone**: https://www.pinecone.io/
- **Hugging Face**: https://huggingface.co/
- **Next.js**: https://nextjs.org/
- **FastAPI**: https://fastapi.tiangolo.com/

---

**Document Version**: 1.0  
**Last Updated**: 2026-02-17  
**Maintained By**: FinChat Development Team
