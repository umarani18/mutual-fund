"""Data models for mutual fund recommendations"""

from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime


class FundMetrics(BaseModel):
    """Fund performance metrics"""
    nav: Optional[float] = Field(None, description="Net Asset Value")
    return_1y: Optional[float] = Field(None, description="1-year returns %")
    return_3y: Optional[float] = Field(None, description="3-year returns %")
    return_5y: Optional[float] = Field(None, description="5-year returns %")
    return_10y: Optional[float] = Field(None, description="10-year returns %")
    cagr: Optional[float] = Field(None, description="Compound Annual Growth Rate")
    sharpe: Optional[float] = Field(None, description="Sharpe Ratio (Risk Adjusted)")
    sortino: Optional[float] = Field(None, description="Sortino Ratio")
    std_dev: Optional[float] = Field(None, description="Standard Deviation (Volatility)")
    beta: Optional[float] = Field(None, description="Beta (Market Sensitivity)")
    alpha: Optional[float] = Field(None, description="Alpha (Excess Returns)")
    max_drawdown: Optional[float] = Field(None, description="Maximum Drawdown")
    downside_risk: Optional[float] = Field(None, description="Downside Risk")
    rolling_return_1y_avg: Optional[float] = Field(None, description="1Y Rolling Average Return")
    tracking_error: Optional[float] = Field(None, description="Tracking Error")
    expense_ratio: Optional[float] = Field(None, description="Expense ratio %")
    aum: Optional[float] = Field(None, description="Assets Under Management in Crores")
    inception_date: Optional[str] = Field(None, description="Fund inception date")
    calendar_returns: Optional[List[dict]] = Field(None, description="Historical calendar year returns")
    monthly_returns: Optional[List[dict]] = Field(None, description="Historical monthly returns")
    # Rule #9: Category baseline fields (computed from the filtered subset)
    category_baseline_mean: Optional[float] = Field(None, description="Category average for primary metric")
    vs_category_avg: Optional[float] = Field(None, description="Fund return minus category average")
    category_expense_ratio_avg: Optional[float] = Field(None, description="Category average expense ratio")
    category_turnover_avg: Optional[float] = Field(None, description="Category average portfolio turnover")


class MutualFundRecommendation(BaseModel):
    """Single mutual fund recommendation"""
    rank: Optional[int] = Field(None, description="Recommendation rank (1-5)")
    fund_name: str = Field(..., description="Name of the mutual fund")
    fund_code: str = Field(..., description="Fund identifier/code")
    category: str = Field(..., description="Fund category (e.g., Equity, Debt, Hybrid)")
    sub_category: Optional[str] = Field(None, description="Sub-category if available")
    reason: str = Field(..., description="Detailed reason for recommendation")
    explanation: str = Field(..., description="Educational explanation about the fund")
    key_highlights: List[str] = Field(..., description="Key highlights of the fund")
    metrics: Optional[FundMetrics] = Field(None, description="Fund metrics")
    risk_level: str = Field(..., description="Risk level: low, medium, high")
    suitability_score: Optional[float] = Field(None, ge=0, le=100, description="Suitability score 0-100")
    nav_date: Optional[str] = Field(None, description="Date of the latest available NAV")
    url: Optional[str] = Field(None, description="Fund information URL")
    # Rule #6: NAV staleness flag
    nav_stale: Optional[bool] = Field(None, description="True if NAV is older than 5 business days")
    nav_age_days: Optional[int] = Field(None, description="Age of the NAV in calendar days")
    # Rule #13: Volatility band classification
    volatility_band: Optional[str] = Field(None, description="Volatility band: Very Low/Low/Moderate/High/Very High")


class SuggestionResponse(BaseModel):
    """Response model for suggestion endpoint"""
    status: str = Field(..., description="Response status")
    chat_response: str = Field(..., description="Personalized AI conversational response")
    recommendations: List[MutualFundRecommendation] = Field(..., description="List of recommendations")
    timestamp: str = Field(..., description="Response timestamp")
    educational_note: str = Field(..., description="Educational disclaimer")
    total_recommendations: int = Field(..., description="Total number of recommendations")
    
    class Config:
        json_schema_extra = {
            "example": {
                "status": "success",
                "recommendations": [],
                "timestamp": "2024-01-28T10:00:00",
                "educational_note": "This is an educational tool...",
                "total_recommendations": 5
            }
        }


class MutualFund(BaseModel):
    """Mutual fund basic information"""
    code: str = Field(..., description="Fund code")
    name: str = Field(..., description="Fund name")
    category: str = Field(..., description="Fund category")
    amc: Optional[str] = Field(None, description="Asset Management Company")
    nav: Optional[float] = Field(None, description="Current NAV")
    launch_date: Optional[str] = Field(None, description="Fund launch date")


class CategoryInfo(BaseModel):
    """Category information"""
    name: str
    count: int
    description: Optional[str] = None
