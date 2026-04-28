"""
Mutual Fund Suggestion System - FastAPI Backend
An educational tool for getting accurate mutual fund suggestions based on user prompts.
"""

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from pydantic import BaseModel, Field
from typing import List, Optional
import logging
import os
from datetime import datetime
import uvicorn
from agents.mf_agent import MutualFundAgent
from models.recommendation import MutualFundRecommendation, SuggestionResponse
from models.user import UserSignup, UserLogin, LoginResponse, SignupResponse, UserResponse
from services.amfi_service import AmfiService
from services.auth_service import AuthService
from services.analytics_service import AnalyticsService
from utils.logger import setup_logger
from dotenv import load_dotenv
from services.chat_service import ChatService
from models.chat import ChatCreate, ChatMessage, ChatHistoryResponse, ChatSessionResponse
from fastapi import Header, Depends

# Load environment variables
load_dotenv()

# If running in AWS Lambda, explicitly unset AWS_PROFILE to avoid boto3 lookup errors.
# Lambda uses IAM roles, so we should not try to use a local profile.
if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
    if "AWS_PROFILE" in os.environ:
        os.environ.pop("AWS_PROFILE")
    # Also force DEBUG to False in production
    os.environ["DEBUG"] = "False"

# Setup logging - Configure root logger to capture logs from all modules
setup_logger() 
logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(
    title="Mutual Fund Suggestion System",
    description="Educational tool for mutual fund recommendations using AI",
    version="1.0.0"
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

@app.middleware("http")
async def log_requests(request: Request, call_next):
    origin = request.headers.get("origin")
    logger.info(f"Incoming request: {request.method} {request.url.path} | Origin: {origin}")
    response = await call_next(request)
    return response

# AWS Lambda Handler
handler = Mangum(app)

# Initialize services
amfi_service = None
mf_agent = None
auth_service = None
chat_service = None
analytics_service = None


class UserQuery(BaseModel):
    """User query model"""
    prompt: str = Field(..., min_length=2, max_length=2000, description="User's investment query")
    chat_id: Optional[str] = Field(None, description="Current chat creation timestamp (used as session ID)")
    compliance_modules: Optional[List[int]] = Field(None, description="List of compliance modules (1, 2, 3) to enable")

class ChatDeleteRequest(BaseModel):
    """Request model for deleting a chat"""
    timestamp: str


class HealthCheck(BaseModel):
    """Health check response model"""
    status: str
    timestamp: str
    version: str


class CompareRequest(BaseModel):
    fund_ids: List[str] = Field(..., min_length=2, description="Fund scheme codes to compare")
    benchmark_id: Optional[str] = Field(None, description="Optional benchmark code")
    period: str = Field("3Y", description="1Y, 3Y, 5Y, since_inception")
    metrics: Optional[List[str]] = Field(None, description="Requested metrics")


class ScreeningRule(BaseModel):
    metric: str
    operator: str
    value: Optional[float] = None
    value_min: Optional[float] = None
    value_max: Optional[float] = None


class ScreeningRequest(BaseModel):
    category: Optional[str] = None
    rules: List[ScreeningRule] = Field(default_factory=list)
    limit: int = Field(50, ge=1, le=500)
    sort_by: Optional[str] = None
    sort_order: str = Field("desc", description="asc or desc")


class RollingReturnRequest(BaseModel):
    fund_id: str
    rolling_period_years: Optional[int] = Field(3, ge=1, le=10)
    rolling_period_months: Optional[int] = Field(None, ge=1, le=120)
    rolling_period_label: Optional[str] = Field(None, description="Examples: 1M, 2M, 3M, 6M, 1Y, 3Y, 5Y, 10Y")
    frequency: str = Field("daily", description="daily or monthly")


class BenchmarkOutperformanceRequest(BaseModel):
    fund_id: str
    benchmark_id: Optional[str] = None
    period: Optional[str] = None
    frequency: str = Field("annual", description="annual or rolling")


@app.on_event("startup")
async def startup_event():
    """Initialize services on startup"""
    # Re-apply logger setup during startup to ensure it takes effect over uvicorn's defaults
    setup_logger()
    global amfi_service, mf_agent, auth_service, chat_service, analytics_service
    logger.info("=" * 60)
    logger.info("ðŸš€ Starting Mutual Fund Suggestion System")
    logger.info("=" * 60)
    
    try:
        logger.info("Initializing AMFI Service...")
        amfi_service = AmfiService()
        logger.info("AMFI Service initialized")

        logger.info("Initializing MutualFundAgent...")
        mf_agent = MutualFundAgent(amfi_service=amfi_service)
        logger.info("MutualFundAgent initialized")
        
        logger.info("Initializing AuthService...")
        auth_service = AuthService()
        logger.info("AuthService initialized")

        logger.info("Initializing ChatService...")
        chat_service = ChatService()
        logger.info("ChatService initialized")

        logger.info("Initializing AnalyticsService...")
        analytics_service = AnalyticsService(amfi_service=amfi_service)
        logger.info("AnalyticsService initialized")
        
        logger.info("=" * 60)
        logger.info("All services initialized successfully!")
        logger.info("=" * 60)
    except Exception as e:
        logger.error(f"âŒ Error initializing services: {str(e)}")
        logger.error("Continuing with limited functionality...")

async def get_current_user(authorization: str = Header(None)):
    """Dependency to get the current authenticated user"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid token")
    
    token = authorization.split(" ")[1]
    global auth_service
    if not auth_service:
        auth_service = AuthService()
        
    user = auth_service.get_user_from_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token")
    return user


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup on shutdown"""
    logger.info("Shutting down Mutual Fund Suggestion System")


@app.get("/health", response_model=HealthCheck)
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
        "version": "1.0.0"
    }


@app.post("/api/v1/suggest", response_model=SuggestionResponse)
async def get_suggestions(query: UserQuery, user: dict = Depends(get_current_user)):
    """
    Get mutual fund suggestions based on user prompt ONLY.
    """
    global mf_agent, amfi_service, chat_service
    
    # Lazy init for Lambda
    if not amfi_service:
        amfi_service = AmfiService()
    if not mf_agent:
        mf_agent = MutualFundAgent(amfi_service=amfi_service)
    if not chat_service:
        chat_service = ChatService()
        
    if not mf_agent:
        raise HTTPException(
            status_code=500,
            detail="Agent not initialized"
        )
    
    try:
        logger.info(f"\n{'='*80}")
        logger.info(f"ðŸ“¨ New Request from {user['email']}: {query.prompt[:60]}...")
        logger.info(f"{'='*80}")
        
        # Get response from agent
        agent_result = await mf_agent.get_response(
            user_prompt=query.prompt, 
            manual_modules=query.compliance_modules
        )
        
        recommendations = agent_result.get("recommendations", [])
        chat_text = agent_result.get("response", "I've analyzed your query and here are my thoughts.")
        
        # Store in chat history if chatId (timestamp) is provided
        if query.chat_id:
            # Store user message
            chat_service.add_message(
                user_id=user['email'],
                timestamp=query.chat_id,
                message=ChatMessage(role='user', content=query.prompt)
            )
            # Store assistant message
            chat_service.add_message(
                user_id=user['email'],
                timestamp=query.chat_id,
                message=ChatMessage(
                    role='assistant', 
                    content=chat_text,
                    type=agent_result.get("type", "recommendation"),
                    recommendations=recommendations
                )
            )
            logger.info(f"Stored message in chat: {query.chat_id}")

        response = SuggestionResponse(
            status="success",
            chat_response=chat_text,
            recommendations=recommendations,
            timestamp=datetime.utcnow().isoformat(),
            educational_note="This is an AI-powered educational tool. Not financial advice. Consult a professional before investing.",
            total_recommendations=len(recommendations)
        )
        
        logger.info(f"âœ… Sent {len(recommendations)} recommendations and conversational reply")
        logger.info(f"{'='*80}\n")
        
        return response
        
    except Exception as e:
        logger.error(f"âŒ Error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Error generating suggestions: {str(e)}"
        )


# ===================================
# Chat History Endpoints
# ===================================

@app.get("/api/v1/chats", response_model=ChatHistoryResponse)
async def list_chats(user: dict = Depends(get_current_user)):
    """List all chats for the current user"""
    global chat_service
    if not chat_service:
        chat_service = ChatService()
    
    chats = chat_service.get_user_chats(user['email'])
    return {
        "status": "success",
        "chats": chats
    }

@app.post("/api/v1/chats", response_model=ChatSessionResponse)
async def create_chat(chat_data: ChatCreate, user: dict = Depends(get_current_user)):
    """Create a new chat session"""
    global chat_service
    if not chat_service:
        chat_service = ChatService()
    
    chat = chat_service.create_chat(user['email'], chat_data.title)
    return {
        "status": "success",
        "chat": chat
    }

@app.get("/api/v1/chats/{chat_timestamp}", response_model=ChatSessionResponse)
async def get_chat(chat_timestamp: str, user: dict = Depends(get_current_user)):
    """Get history of a specific chat using its creation timestamp"""
    global chat_service
    if not chat_service:
        chat_service = ChatService()
    
    chat = chat_service.get_chat_session(user['email'], chat_timestamp)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    
    return {
        "status": "success",
        "chat": chat
    }

@app.post("/api/v1/chats/delete")
async def delete_chat_post(request: ChatDeleteRequest, user: dict = Depends(get_current_user)):
    """Delete a chat session using POST to bypass Gateway path issues"""
    global chat_service
    if not chat_service:
        chat_service = ChatService()
    
    if request.timestamp == "all":
        success = chat_service.delete_all_user_chats(user['email'])
    else:
        success = chat_service.delete_chat(user['email'], request.timestamp)
        
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete chat")
    
    return {"status": "success", "message": "History updated"}

@app.delete("/api/v1/chats/{chat_timestamp}")
async def delete_chat(chat_timestamp: str, user: dict = Depends(get_current_user)):
    """Delete a chat session using its creation timestamp (Legacy support)"""
    global chat_service
    if not chat_service:
        chat_service = ChatService()
    
    if chat_timestamp == "all":
        success = chat_service.delete_all_user_chats(user['email'])
    else:
        success = chat_service.delete_chat(user['email'], chat_timestamp)
        
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete chat")
    
    return {"status": "success", "message": "History updated"}


# ===================================
# AWS Lambda Route Aliases for Chat
# ===================================

@app.get("/chats", response_model=ChatHistoryResponse)
async def list_chats_alias(user: dict = Depends(get_current_user)):
    """Lambda alias for listing chats"""
    return await list_chats(user)

@app.post("/chats", response_model=ChatSessionResponse)
async def create_chat_alias(chat_data: ChatCreate, user: dict = Depends(get_current_user)):
    """Lambda alias for creating a chat"""
    return await create_chat(chat_data, user)

@app.get("/chats/{chat_timestamp}", response_model=ChatSessionResponse)
async def get_chat_alias(chat_timestamp: str, user: dict = Depends(get_current_user)):
    """Lambda alias for getting chat history"""
    return await get_chat(chat_timestamp, user)

@app.delete("/chats/{chat_timestamp}")
async def delete_chat_alias(chat_timestamp: str, user: dict = Depends(get_current_user)):
    """Lambda alias for deleting a chat"""
    return await delete_chat(chat_timestamp, user)

@app.post("/chats/delete")
async def delete_chat_post_alias(request: ChatDeleteRequest, user: dict = Depends(get_current_user)):
    """Lambda alias for deleting a chat via POST"""
    return await delete_chat_post(request, user)


@app.post("/predict", response_model=SuggestionResponse)
async def predict_endpoint(query: UserQuery, user: dict = Depends(get_current_user)):
    """Alias for /api/v1/suggest specifically for AWS prediction endpoint"""
    return await get_suggestions(query, user)


@app.get("/api/v1/mutual-funds")
async def list_mutual_funds(category: Optional[str] = None, limit: int = 10):
    """Get list of mutual funds from AMFI daily NAV snapshot"""
    global amfi_service
    if not amfi_service:
        amfi_service = AmfiService()
        
    if not amfi_service:
        raise HTTPException(
            status_code=500,
            detail="Service not initialized"
        )
    
    
    try:
        items = amfi_service.fetch_daily_nav()
        funds = []
        for item in items:
            fund = {
                "code": item.get("scheme_code"),
                "name": item.get("scheme_name"),
                "category": item.get("category", "Other"),
                "nav": item.get("nav"),
            }
            if category:
                if fund["category"].lower() != category.lower():
                    continue
            funds.append(fund)
            if len(funds) >= limit:
                break
        return {
            "status": "success",
            "count": len(funds),
            "funds": funds
        }
    except Exception as e:
        logger.error(f"Error fetching mutual funds from AMFI: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching mutual funds: {str(e)}"
        )

@app.get("/api/v1/fund-details/{fund_code}")
async def get_fund_details(fund_code: str):
    """Get fund details from DynamoDB using scheme code or fund name."""
    global amfi_service
    if not amfi_service:
        amfi_service = AmfiService()

    if not amfi_service:
        raise HTTPException(
            status_code=500,
            detail="Service not initialized"
        )


    try:
        fund = amfi_service.get_fund_by_identifier(fund_code)
        if not fund:
             raise HTTPException(status_code=404, detail=f"Could not find fund with code or name: {fund_code}")

        return {
            "status": "success",
            "fund": {
                "code": fund.get("scheme_code"),
                "name": fund.get("scheme_name"),
                "category": fund.get("category", "Other"),
                "nav": fund.get("nav"),
                "nav_date": fund.get("nav_date"),
                "isin_growth": fund.get("isin_growth"),
                "isin_div_reinvest": fund.get("isin_div_reinvest"),
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching fund details from AMFI: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching fund details: {str(e)}"
        )


@app.get("/api/v1/fund-metrics/{scheme_code}")
async def get_fund_metrics(scheme_code: str):
    """
    Get detailed fund metrics and NAV time series for a scheme code or fund name.
    USES PRECOMPUTED DATA FROM DYNAMODB for speed.
    Only NAV history for the chart is fetched live.
    """
    global amfi_service
    if not amfi_service:
        amfi_service = AmfiService()

    if not amfi_service:
        raise HTTPException(
            status_code=500,
            detail="Service not initialized"
        )

    try:
        # 0. Resolve name to code from DynamoDB only
        resolved_code = amfi_service.resolve_fund_code_by_identifier(scheme_code)
        if not resolved_code:
            raise HTTPException(status_code=404, detail=f"Could not find fund with code or name: {scheme_code}")
        
        scheme_code = resolved_code

        # 1. Fetch the master record which contains precomputed metrics & category averages
        master = amfi_service.get_fund_master(scheme_code)
        
        # Fallback to MFAPI if not in our DB (rare)
        if not master:
            logger.info(f"Fund {scheme_code} not in DB, trying MFAPI fallback")
            master = amfi_service.get_fund_master_fallback(scheme_code)
            
        if not master:
            raise HTTPException(status_code=404, detail="Fund record not found.")

        category_name = master.get("category") or "Other"
        cat_averages = master.get("category_averages")
        cat_averages = amfi_service._sanitize_category_averages(cat_averages, category_name)
        if category_name and not amfi_service._fundamentals_not_applicable(category_name):
            has_any_valid_category_fundamental = isinstance(cat_averages, dict) and any(
                amfi_service._is_valid_fundamental_value(key, cat_averages.get(key))
                for key in amfi_service._fundamental_metric_keys()
            )
            if not has_any_valid_category_fundamental:
                refreshed_averages = amfi_service.get_category_averages(category_name)
                cat_averages = amfi_service._sanitize_category_averages(refreshed_averages, category_name)
        master["category_averages"] = cat_averages

        resolved_fundamentals = amfi_service._resolve_portfolio_fundamentals(
            master=master,
            computed_metrics={},
            category_hint=category_name,
        )

        # 2. Extract metrics from the DB record
        # These are populated by the sync_universe_metrics cron job
        metrics = {
            "cagr": master.get("cagr"),
            "sharpe": master.get("sharpe"),
            "std_dev": master.get("std_dev"),
            "max_drawdown": master.get("max_drawdown"),
            "consistency_score": master.get("consistency_score"),
            "alpha": master.get("alpha"),
            "beta": master.get("beta"),
            "sortino": master.get("sortino"),
            "downside_risk": master.get("downside_risk"),
            "rolling_return_1y_avg": master.get("rolling_return_1y_avg"),
            "inception_date": master.get("inception_date"),
            "calendar_returns": master.get("calendar_returns", []),
            "return_1w": master.get("return_1w"),
            "return_1m": master.get("return_1m"),
            "return_3m": master.get("return_3m"),
            "return_6m": master.get("return_6m"),
            "return_ytd": master.get("return_ytd"),
            "expense_ratio": master.get("expense_ratio"),
            "portfolio_turnover": master.get("portfolio_turnover"),
            "pe_ratio": resolved_fundamentals.get("pe_ratio"),
            "pb_ratio": resolved_fundamentals.get("pb_ratio"),
            "price_to_sales": resolved_fundamentals.get("price_to_sales"),
            "price_to_cash_flow": resolved_fundamentals.get("price_to_cash_flow"),
            "dividend_yield": resolved_fundamentals.get("dividend_yield"),
            "sales_growth": resolved_fundamentals.get("sales_growth"),
        }
        
        # Add year-wise returns
        for y in range(1, 11):
            metrics[f"return_{y}y"] = master.get(f"return_{y}y")
            metrics[f"return_{y}y_abs"] = master.get(f"return_{y}y_abs")

        # 4. Fetch NAV history for the chart (Still live to ensure maximum precision/freshness)
        series = amfi_service.fetch_nav_timeseries(scheme_code)
        
        # Patch series with latest DB NAV if it's newer
        if master.get("nav") and master.get("nav_date"):
            latest_db_date = master["nav_date"]
            if not series or series[-1]["nav_date"] < latest_db_date:
                series.append({
                    "scheme_code": str(scheme_code),
                    "nav_date": latest_db_date,
                    "nav_value": float(master["nav"])
                })
                series.sort(key=lambda x: x["nav_date"])

        # Sample history for chart (limit to 1500 points)
        if len(series) > 1500:
            step = len(series) // 1500
            nav_history = series[::step]
            if nav_history[-1]["nav_date"] != series[-1]["nav_date"]:
                nav_history.append(series[-1])
        else:
            nav_history = series

        # 5. Build final Fund Master object for the UI
        fund_master = {
            "scheme_code": master.get("scheme_code"),
            "scheme_name": master.get("scheme_name"),
            "fund_house": master.get("amc_name") or "Asset Management Co",
            "category": master.get("category") or "Other",
            "sub_category": master.get("fund_type") or master.get("scheme_type") or "Standard",
            "nav": master.get("nav"),
            "nav_date": master.get("nav_date"),
            "isin_growth": master.get("isin_growth"),
            "isin_div_reinvest": master.get("isin_div_reinvest"),
            "fund_manager": master.get("fund_manager") or "Institutional Team",
            "launch_date": master.get("inception_date"),
            "benchmark": master.get("benchmark") or "NIFTY 50 Total Return Index",
            "min_sip": master.get("min_sip") or 500,
            "risk_level": (master.get("risk_profile") or "Moderate").title(),
            "expense_ratio": master.get("expense_ratio"),
            "portfolio_turnover": master.get("portfolio_turnover"),
            "aum": master.get("aum"),
            "aum_date": master.get("aum_date"),
            "aum_source": master.get("aum_source"),
        }

        # 6. Peer comparison (Still a scan but constrained by category)
        peers = amfi_service.get_peer_comparison(fund_master["category"], limit=10)

        return {
            "status": "success",
            "fund_master": fund_master,
            "fund_metrics": metrics,
            "category_averages": cat_averages,
            "nav_history": nav_history,
            "peers": peers
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching fast fund metrics: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching fund metrics: {str(e)}"
        )

@app.get("/api/v1/categories")
async def get_fund_categories():
    """Get available mutual fund categories (inferred from AMFI snapshot)"""
    global amfi_service
    if not amfi_service:
        amfi_service = AmfiService()

    if not amfi_service:
        raise HTTPException(
            status_code=500,
            detail="Service not initialized"
        )


    try:
        items = amfi_service.fetch_daily_nav()
        categories = {}
        for item in items:
            cat = AmfiService.extract_category(item.get("scheme_name", ""))
            categories[cat.lower()] = cat

        return {
            "status": "success",
            "categories": categories
        }
    except Exception as e:
        logger.error(f"Error fetching categories from AMFI: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching categories: {str(e)}"
        )


# ===================================
# Analytics Module Endpoints (Phase 1)
# ===================================

@app.post("/api/v1/analytics/compare")
async def analytics_compare(request: CompareRequest):
    """Fund comparison module endpoint."""
    global analytics_service, amfi_service
    if not amfi_service:
        amfi_service = AmfiService()
    if not analytics_service:
        analytics_service = AnalyticsService(amfi_service=amfi_service)

    result = await analytics_service.compare_funds(
        fund_ids=request.fund_ids,
        period=request.period,
        metrics=request.metrics,
        benchmark_id=request.benchmark_id,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Comparison failed"))
    return result


@app.post("/api/v1/analytics/screen")
async def analytics_screen(request: ScreeningRequest):
    """Advanced screening module endpoint."""
    global analytics_service, amfi_service
    if not amfi_service:
        amfi_service = AmfiService()
    if not analytics_service:
        analytics_service = AnalyticsService(amfi_service=amfi_service)

    result = await analytics_service.run_advanced_screen(
        category=request.category,
        rules=[(r.model_dump(exclude_none=True) if hasattr(r, "model_dump") else r.dict(exclude_none=True)) for r in request.rules],
        limit=request.limit,
        sort_by=request.sort_by,
        sort_order=request.sort_order,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Screening failed"))
    return result


@app.post("/api/v1/analytics/rolling-return")
async def analytics_rolling_return(request: RollingReturnRequest):
    """Rolling return analysis endpoint."""
    global analytics_service, amfi_service
    if not amfi_service:
        amfi_service = AmfiService()
    if not analytics_service:
        analytics_service = AnalyticsService(amfi_service=amfi_service)

    result = await analytics_service.get_rolling_analysis(
        scheme_code=request.fund_id,
        period_years=request.rolling_period_years or 3,
        period_months=request.rolling_period_months,
        period_label=request.rolling_period_label,
        frequency=request.frequency,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Rolling analysis failed"))
    return result


@app.post("/api/v1/analytics/benchmark-outperformance")
async def analytics_benchmark_outperformance(request: BenchmarkOutperformanceRequest):
    """Benchmark outperformance endpoint."""
    global analytics_service, amfi_service
    if not amfi_service:
        amfi_service = AmfiService()
    if not analytics_service:
        analytics_service = AnalyticsService(amfi_service=amfi_service)

    result = await analytics_service.get_benchmark_comparison(
        scheme_code=request.fund_id,
        benchmark_id=request.benchmark_id,
        period=request.period,
        frequency=request.frequency,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Benchmark analysis failed"))
    return result


# ===================================
# Authentication Endpoints
# ===================================

@app.post("/api/v1/auth/signup", response_model=SignupResponse)
async def signup(user_data: UserSignup):
    """
    User signup endpoint
    
    Creates a new user account with:
    - Full name validation (min 2 characters)
    - Email validation using regex
    - Password strength validation (min 8 chars, uppercase, lowercase, digit)
    - Password confirmation matching
    - Stores hashed password in database
    """
    global auth_service
    
    # Lazy init for Lambda
    if not auth_service:
        auth_service = AuthService()
    
    if not auth_service:
        raise HTTPException(
            status_code=500,
            detail="Authentication service not initialized"
        )
    
    try:
        logger.info(f"Signup attempt for email: {user_data.email}")
        
        # Create user
        user = auth_service.signup(
            fullname=user_data.fullname,
            email=user_data.email,
            password=user_data.password
        )
        
        if not user:
            logger.warning(f"Signup failed - email already exists: {user_data.email}")
            raise HTTPException(
                status_code=400,
                detail="Email already registered. Please use a different email or login."
            )
        
        logger.info(f"âœ… User created successfully: {user_data.email}")
        
        return SignupResponse(
            status="success",
            message="Account created successfully! You can now login.",
            user=UserResponse(**user)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"âŒ Signup error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Error creating account: {str(e)}"
        )


@app.post("/auth/signup", response_model=SignupResponse)
async def signup_alias(user_data: UserSignup):
    """Alias for /api/v1/auth/signup"""
    return await signup(user_data)


@app.post("/api/v1/auth/login", response_model=LoginResponse)
async def login(credentials: UserLogin):
    """
    User login endpoint
    
    Authenticates user with:
    - Email validation
    - Password verification
    - JWT token generation
    """
    global auth_service
    
    # Lazy init for Lambda
    if not auth_service:
        auth_service = AuthService()
    
    if not auth_service:
        raise HTTPException(
            status_code=500,
            detail="Authentication service not initialized"
        )
    
    try:
        logger.info(f"Login attempt for email: {credentials.email}")
        
        # Authenticate user
        result = auth_service.login(
            email=credentials.email,
            password=credentials.password
        )
        
        if not result:
            logger.warning(f"Login failed for email: {credentials.email}")
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )
        
        logger.info(f"âœ… User logged in successfully: {credentials.email}")
        
        return LoginResponse(
            status="success",
            message="Login successful!",
            access_token=result['access_token'],
            token_type="bearer",
            user=UserResponse(**result['user'])
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"âŒ Login error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Error during login: {str(e)}"
        )


@app.post("/auth/login", response_model=LoginResponse)
async def login_alias(credentials: UserLogin):
    """Alias for /api/v1/auth/login"""
    return await login(credentials)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True
    )

