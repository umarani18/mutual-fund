# Finchat Website Documentation

## 1. What this website is

Finchat is a mutual fund research website.

It helps users:

- log in and manage their account
- ask questions about mutual funds
- get AI-assisted responses
- view fund details
- compare multiple funds
- use a screener to filter funds by rules
- see analytics like rolling returns, alpha, beta, and benchmark comparison

This document is written in a user-understandable way and uses `AI_ARCHITECTURE.md` as a reference.

## 2. Main technology used

### Frontend

The frontend is built using:

- Next.js
- React
- Tailwind CSS
- Radix UI components
- Framer Motion for animations

Frontend folder:

- `frontend/`

This is the part the user sees in the browser.

### Backend

The backend for this website should be understood as:

- `backend_aws/lambda_deploy/`

The backend runs using:

- AWS Lambda
- FastAPI
- Mangum

The backend also uses:

- AWS Cognito for authentication
- AWS DynamoDB for data storage

### Database and services

The website uses:

- DynamoDB for fund data, user profiles, and chat history
- Cognito for login and signup
- MFAPI for fund history and metadata
- AMFI data for fund universe updates
- Groq for AI prompt understanding and response generation
- Pinecone and Hugging Face for RAG-based knowledge answers

## 3. Simple system view

```text
User
  ↓
Frontend (Next.js)
  ↓
API Gateway
  ↓
Backend (AWS Lambda + FastAPI in backend_aws/lambda_deploy)
  ├── AWS Cognito          → login/signup/authentication
  ├── AWS DynamoDB         → fund data, user profiles, chat history
  ├── MFAPI                → fund history and metadata
  ├── AMFI Data            → daily mutual fund universe updates
  ├── Groq                 → AI prompt understanding and response generation
  ├── Pinecone             → knowledge retrieval
  └── Hugging Face         → embeddings for RAG
```

## 4. Main website workflow

This is the overall website flow:

1. User opens the Next.js website.
2. User signs up or logs in.
3. Frontend stores the login token in session storage.
4. User goes to the assistant or another feature page.
5. Frontend sends requests to the backend on AWS Lambda.
6. Backend checks the user token.
7. Backend reads data from DynamoDB or external APIs.
8. Backend sends the final result back to the frontend.
9. Frontend shows the result to the user.

## 5. Login and signup workflow

### What happens

1. User opens login or signup page.
2. Frontend sends the form data to backend.
3. Backend uses AWS Cognito to create or verify the user.
4. Backend stores or reads user profile information in DynamoDB.
5. Backend returns a token and user information.
6. Frontend stores the token and marks the user as logged in.

### Data flow diagram

```text
User enters login or signup details
    ↓
Frontend (Next.js login/signup page)
    ↓
HTTP request to backend auth endpoint
    ↓
Backend (AWS Lambda / FastAPI)
    ↓
AuthService
    ↓
┌───────────────────────────────┬────────────────────────────────┐
│                               │                                │
Signup Flow                     Login Flow
│                               │
Create user in Cognito          Authenticate user in Cognito
│                               │
Create user profile in          Read user profile from
DynamoDB                        DynamoDB
│                               │
└───────────────────────────────┴────────────────────────────────┘
    ↓
Return token + user information
    ↓
Frontend stores token in sessionStorage
    ↓
User is considered logged in
```

## 6. AI assistant workflow

This is the most important workflow in the website.

### User prompt to output flow

1. User types a prompt in the assistant page.
2. Frontend sends the prompt to the backend.
3. Backend checks whether the user is authenticated.
4. Backend passes the prompt into the AI assistant flow.
5. The assistant decides what type of request it is.
6. If it is a recommendation query:
   - it filters mutual fund data
   - calculates metrics if needed
   - ranks matching funds
   - prepares recommendations
7. If it is an educational or explanatory query:
   - it may use RAG
   - it may call Groq for a natural language answer
8. Backend returns:
   - chat response text
   - recommendation cards if applicable
9. If chat history is active, the conversation is saved in DynamoDB.
10. Frontend displays the answer.

### Data flow diagram

```text
User Prompt
    ↓
Frontend (Next.js Assistant Page)
    ↓ HTTP POST /api/v1/suggest
API Gateway
    ↓
Backend (AWS Lambda / FastAPI)
    ↓
Authentication Check
    ↓
get_suggestions()
    ↓
MutualFundAgent.get_response()
    ↓
Compliance Check
    ↓
Greeting / off-topic / blocked-advisory check
    ↓
Intent Parsing
    ↓
Groq extracts structured meaning from the prompt
    ↓
Decision: Does the user need recommendations?
    ↓
┌──────────────────────────────────────┬─────────────────────────────────────────┐
│                                      │                                         │
If recommendation is required          If recommendation is not required
│                                      │
Read fund universe from DynamoDB       Check if the question needs educational
│                                      │ context or explanation
Apply filter rules                     │
│                                      │
Apply compliance rules                 Retrieve knowledge context from Pinecone
│                                      │ using Hugging Face embeddings
If needed, fetch extra metrics         │
from MFAPI and analytics services      Ask Groq to generate the answer
│                                      │ using the retrieved context
Rank matching funds                    │
│                                      │
Build recommendation cards             Build explanation text
│                                      │
└──────────────────────────────────────┴─────────────────────────────────────────┘
    ↓
Response Assembly
    ↓
Add chat text
    ↓
Add recommendation list if available
    ↓
Chat History Save (DynamoDB)
    ↓
JSON API Response
    ↓
Frontend Rendering
```

### What data is used in this flow

- User prompt comes from the frontend input box
- User identity comes from Cognito token data
- Fund master data comes from DynamoDB
- Historical NAV data comes from MFAPI when needed
- Knowledge context comes from Pinecone
- Embeddings are generated using Hugging Face
- AI response text and intent parsing use Groq

### Detailed decision flow

```text
User enters prompt
    ↓
Prompt reaches backend
    ↓
Is user authenticated?
    ├── No  → return authentication error
    └── Yes
         ↓
         Is the prompt blocked by compliance rules?
         ├── Yes → return blocked / safe response
         └── No
              ↓
              Is it a greeting or off-topic message?
              ├── Yes → return direct conversational response
              └── No
                   ↓
                   Parse user intent
                   ↓
                   Does the intent require fund recommendations?
                   ├── Yes
                   │    ↓
                   │    Load fund universe
                   │    ↓
                   │    Filter funds
                   │    ↓
                   │    Apply analytics and compliance checks
                   │    ↓
                   │    Rank and select funds
                   │    ↓
                   │    Build recommendation response
                   │
                   └── No
                        ↓
                        Does the question need knowledge context?
                        ├── Yes → use RAG + Groq
                        └── No  → use direct explanatory response
                             ↓
                             Build chat response
                   ↓
                   Save chat if chat_id exists
                   ↓
                   Send final response to frontend
```

## 7. Fund details page workflow

The fund details page shows deep information for one fund.

### What happens

1. User opens a fund details page.
2. Frontend calls the backend with the scheme code.
3. Backend gets:
   - fund master data from DynamoDB
   - precomputed metrics from DynamoDB
   - NAV history from MFAPI
4. Backend prepares one complete response.
5. Frontend renders:
   - basic fund info
   - metrics
   - NAV chart
   - category averages
   - peer funds

### Output shown to the user

- fund name
- fund house
- category
- NAV and NAV date
- return metrics
- Sharpe, alpha, beta, drawdown
- AUM and expense ratio
- benchmark
- charts and peer comparison

### Data flow diagram

```text
User opens Fund Details Page
    ↓
Frontend calls /api/v1/fund-metrics/{scheme_code}
    ↓
API Gateway
    ↓
Backend (AWS Lambda / FastAPI)
    ↓
get_fund_metrics()
    ↓
┌──────────────────────────┬─────────────────────────────┬──────────────────────────┐
│                          │                             │                          │
Fund Master Read           Live NAV History Fetch        Peer / Category Read
(DynamoDB mfAmfiNav)       (MFAPI)                       (DynamoDB)
│                          │                             │
└──────────────────────────┴─────────────────────────────┴──────────────────────────┘
    ↓
Fund Details Response Assembly
    ↓
JSON API Response
    ↓
Frontend renders details, metrics, chart, averages, peers
```

### Detailed backend steps

```text
User opens details page
    ↓
Frontend sends scheme code
    ↓
Backend receives scheme code
    ↓
Read fund master row from DynamoDB
    ↓
Is fund master found?
    ├── No  → try fallback source
    └── Yes
         ↓
         Read precomputed metrics from DynamoDB row
         ↓
         Fetch NAV history from MFAPI for chart data
         ↓
         Load peer funds from DynamoDB
         ↓
         Load category averages from DynamoDB
         ↓
         Assemble one response object
         ↓
         Return to frontend
```

## 8. Screener workflow

The screener helps users filter funds using rules.

### What happens

1. User opens the screener page.
2. User selects rules like:
   - category
   - AUM
   - expense ratio
   - CAGR
   - Sharpe
3. Frontend sends the screening payload to backend.
4. Backend loads the fund universe from DynamoDB.
5. Backend applies the rules.
6. Backend sorts the results.
7. Backend sends the filtered list back.
8. Frontend shows the table of matching funds.

### Example use cases

- show equity funds with high CAGR
- show funds with low expense ratio
- show funds with low drawdown

### Data flow diagram

```text
User selects screener rules
    ↓
Frontend Screener Page
    ↓ HTTP POST /api/v1/analytics/screen
API Gateway
    ↓
Backend (AWS Lambda / FastAPI)
    ↓
AnalyticsService.run_advanced_screen()
    ↓
QueryExecutor.execute()
    ↓
DynamoDB fund universe load
    ↓
Rule parsing
    ↓
Filter engine
    ↓
Sorting and limiting
    ↓
JSON API Response
    ↓
Frontend renders fund table
```

### Detailed backend steps

```text
User creates screener rules
    ↓
Rules reach backend
    ↓
AnalyticsService.run_advanced_screen()
    ↓
QueryExecutor.execute()
    ↓
Load fund universe from DynamoDB
    ↓
Apply category filter
    ↓
Parse all screener rules
    ↓
Apply rule engine to each fund row
    ↓
Sort matching funds
    ↓
Apply result limit
    ↓
Return filtered fund list
```

## 9. Compare funds workflow

The compare page helps users compare multiple funds side by side.

### What happens

1. User selects multiple funds.
2. Frontend sends the selected fund IDs to backend.
3. Backend loads each fund's data and history.
4. Backend aligns the data to the same period.
5. Backend calculates comparison values.
6. Frontend shows:
   - side-by-side metrics
   - mini charts
   - comparison chart
   - benchmark and risk values

### Output shown to the user

- return comparison
- CAGR comparison
- risk comparison
- Sharpe and beta comparison
- alpha and drawdown comparison
- AUM and expense ratio comparison

### Data flow diagram

```text
User selects funds to compare
    ↓
Frontend Compare Page
    ↓ HTTP POST /api/v1/analytics/compare
API Gateway
    ↓
Backend (AWS Lambda / FastAPI)
    ↓
AnalyticsService.compare_funds()
    ↓
ComparisonService.compare_funds()
    ↓
┌──────────────────────────┬────────────────────────────┐
│                          │                            │
Fund Master Read           NAV History Read
(DynamoDB)                 (MFAPI)
│                          │
└──────────────────────────┴────────────────────────────┘
    ↓
Period alignment
    ↓
Metric calculation
    ↓
Comparison response assembly
    ↓
JSON API Response
    ↓
Frontend renders comparison dashboard
```

### Detailed backend steps

```text
User selects multiple funds
    ↓
Fund codes reach backend
    ↓
ComparisonService.compare_funds()
    ↓
Load each fund master from DynamoDB
    ↓
Load each fund NAV history from MFAPI
    ↓
Slice all funds to the selected comparison period
    ↓
Align all funds to a common date range
    ↓
Calculate requested metrics
    ↓
Assemble comparison payload
    ↓
Return result to frontend
```

## 10. Rolling return and benchmark workflows

### Rolling return

This feature shows how a fund performed across rolling windows instead of only one fixed time period.

What happens:

1. Frontend requests rolling return analysis.
2. Backend loads NAV history.
3. Backend calculates rolling return values.
4. Backend returns summary metrics.
5. Frontend displays the result.

```text
Frontend request
    ↓
/api/v1/analytics/rolling-return
    ↓
Backend
    ↓
AnalyticsService.get_rolling_analysis()
    ↓
MFAPI NAV history fetch
    ↓
RollingEngine calculation
    ↓
JSON API Response
    ↓
Frontend display
```

Detailed decision path:

```text
Receive scheme code and period
    ↓
Load NAV history from MFAPI
    ↓
Resolve the period label or months/years
    ↓
Sample data based on frequency
    ↓
Calculate rolling returns
    ↓
Summarize rolling statistics
    ↓
Return rolling output
```

### Benchmark outperformance

This feature shows how a fund performed against a benchmark.

What happens:

1. Frontend sends the scheme code and optional benchmark.
2. Backend loads fund history.
3. Backend loads benchmark data.
4. Backend calculates:
   - alpha
   - beta
   - excess return
   - outperformance ratio
5. Frontend displays the benchmark comparison.

```text
Frontend request
    ↓
/api/v1/analytics/benchmark-outperformance
    ↓
Backend
    ↓
AnalyticsService.get_benchmark_comparison()
    ↓
MFAPI fund NAV history
    ↓
Benchmark data fetch
    ↓
Alpha/Beta/Excess Return calculation
    ↓
JSON API Response
    ↓
Frontend display
```

Detailed decision path:

```text
Receive scheme code and benchmark request
    ↓
Load fund NAV history
    ↓
Read fund category from DynamoDB
    ↓
If benchmark not provided, map benchmark from category
    ↓
Load benchmark series
    ↓
Align fund and benchmark history
    ↓
Calculate beta
    ↓
Calculate alpha
    ↓
Calculate excess return and outperformance ratio
    ↓
Return benchmark analysis response
```

## 11. Chat history workflow

Chat history lets users continue old conversations.

### What happens

1. User creates or opens a chat.
2. Each prompt and response can be saved.
3. Backend writes chat messages into DynamoDB.
4. User can:
   - view past chats
   - open one chat
   - delete one chat
   - delete all chats

### Data flow diagram

```text
User opens chat history / sends prompt with chat_id
    ↓
Frontend
    ↓
Backend chat endpoints
    ↓
ChatService
    ↓
DynamoDB mfChatHistory
    ↓
Saved / loaded chat data
    ↓
Frontend renders chat sessions
```

### Detailed backend steps

```text
Frontend sends chat action
    ↓
Backend chat endpoint receives request
    ↓
ChatService decides the action
    ├── create new chat
    ├── read all chats
    ├── read one chat
    ├── append message
    ├── delete one chat
    └── delete all chats
    ↓
Perform DynamoDB operation
    ↓
Return chat data or success status
```

## 12. Scheduled data update workflow

The website also has a background workflow to keep fund data updated.

### What happens

1. AWS EventBridge triggers the scheduled backend job.
2. Backend downloads the latest fund universe data.
3. Backend updates DynamoDB.
4. Backend recalculates metrics for funds.
5. Backend updates category averages and benchmark-related values.
6. The website then serves this precomputed data quickly to users.

### What data sources are used in scheduled sync

During the scheduled backend sync, the system uses multiple sources:

- AMFI daily NAV data
  - used to refresh the latest active fund universe
  - used to update latest NAV, scheme name, category, AMC name, and other base fields
- MFAPI
  - used to fetch historical NAV series for each fund
  - used to calculate returns, CAGR, Sharpe, drawdown, alpha, beta, and rolling metrics
  - used to read available scheme metadata such as expense ratio, turnover, alpha, and beta when present
- Benchmark/index data source
  - used to calculate benchmark comparison values like alpha and beta
  - benchmark series are fetched through the backend benchmark service
- AUM sources
  - used to estimate current AUM and store it in DynamoDB
  - the system tries scheme-level or category-level AUM sources in this order:
    - DSP factsheet source for DSP funds
    - AMFI scheme-level AUM feed
    - AMFI monthly category AUM report

### How AUM is obtained in the scheduled workflow

AUM is not taken from only one fixed source.

The backend uses a layered approach:

1. It first tries to find an official AUM snapshot for the fund.
2. If the fund belongs to DSP, it may use the DSP factsheet source.
3. If scheme-level AMFI AUM is available, it uses that.
4. If exact scheme-level AUM is not available, it falls back to AMFI monthly category-level AUM.
5. Once official AUM is found, the backend estimates current AUM using:
   - reported AUM
   - NAV on or near the reporting date
   - latest NAV
6. That estimated AUM is then written into DynamoDB and used by the website.

### AUM estimation logic in simple words

The backend does this:

- take official reported AUM
- find the fund NAV on the AUM reporting date
- estimate fund units from that reporting snapshot
- apply the latest NAV to estimate current AUM

So the AUM shown on the website is a computed current estimate based on official reported AUM plus NAV history.

### Why this is important

This keeps the website fast.

Instead of calculating everything every time a user opens a page, much of the data is already prepared in DynamoDB.

### Data flow diagram

```text
EventBridge Schedule
    ↓
Cron Lambda
    ↓
sync_amfi_data()
    ↓
AMFI Data Download
    ↓
DynamoDB mfAmfiNav update
    ↓
sync_metrics_for_funds()
    ↓
MFAPI history fetch + benchmark data fetch + AUM source lookup
    ↓
Metric calculation
    ↓
DynamoDB metric update
    ↓
sync_category_averages_to_funds()
    ↓
Ready-to-serve precomputed backend data
```

### Detailed backend steps

```text
Scheduled trigger starts cron flow
    ↓
Download latest AMFI data
    ↓
Write latest fund rows into DynamoDB
    ↓
Scan all scheme codes
    ↓
For each scheme:
    ├── fetch NAV history from MFAPI
    ├── fetch available scheme metadata from MFAPI
    ├── fetch benchmark history for alpha/beta calculations
    ├── fetch or resolve official AUM snapshot
    │    ├── DSP factsheet source for DSP schemes
    │    ├── AMFI scheme-level AUM source
    │    └── AMFI category-level monthly AUM source
    ├── compute returns
    ├── compute volatility and drawdown
    ├── compute alpha and beta
    ├── compute cost metrics
    ├── estimate current AUM from official AUM + NAV history
    └── update fund row in DynamoDB
    ↓
Compute category averages
    ↓
Write category averages into fund rows
    ↓
Website now reads fast precomputed values
```

## 13. Main website features

The main user features of this website are:

- login and signup
- AI mutual fund assistant
- saved chat history
- fund details page
- compare funds page
- screener page
- rolling return analytics
- benchmark outperformance analytics
- category and fund listing APIs

## 14. Main folders to understand

### Frontend

- `frontend/`

This is the full Next.js website.

Important areas:

- `frontend/app/`
- `frontend/context/`
- `frontend/lib/api.js`

### Backend

- `backend_aws/lambda_deploy/`

This is the backend package for deployment.

The backend uses:

- AWS Lambda
- Cognito
- DynamoDB

### Infrastructure

- `backend_infra/`

This contains AWS CDK infrastructure code.

## 15. Main backend responsibilities

The backend is responsible for:

- receiving API requests from frontend
- validating logged-in users
- reading and writing data in DynamoDB
- talking to Cognito
- calling external fund data APIs
- running AI assistant logic
- running deterministic analytics calculations
- returning structured responses to frontend

## 16. Data used by the website

The website mainly uses these data sources:

### From DynamoDB

- mutual fund master records
- precomputed metrics
- user profiles
- chat history

### From external APIs

- MFAPI for fund NAV history and metadata
- AMFI for daily mutual fund data
- benchmark data services for benchmark calculations
- Groq for AI reasoning and response generation
- Pinecone and Hugging Face for retrieval-based answers

## 17. Short summary

In simple words:

- `frontend/` is the Next.js website
- `backend_aws/lambda_deploy/` is the backend package
- backend runs on AWS Lambda
- user authentication uses AWS Cognito
- application data is stored in DynamoDB
- user prompts are sent from frontend to backend
- backend processes the request using AI logic, analytics, and stored fund data
- backend sends the final output back to the frontend
- frontend displays the result as chat, tables, details, or analytics views

## 18. One-line architecture summary

Finchat is a Next.js frontend connected to an AWS Lambda backend, with Cognito for authentication, DynamoDB for storage, and AI plus analytics services for mutual fund research workflows.
