from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
from models.recommendation import MutualFundRecommendation

class ChatMessage(BaseModel):
    role: str # 'user' or 'assistant'
    content: str
    type: Optional[str] = None
    recommendations: Optional[List[MutualFundRecommendation]] = None
    timestamp: str = Field(default_factory=lambda: datetime.utcnow().isoformat())

class ChatSession(BaseModel):
    chatId: str
    UserId: str # Changed to match DynamoDB Partition Key
    Timestamp: str # Added to match DynamoDB Sort Key
    title: str
    messages: List[ChatMessage] = []
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())

class ChatCreate(BaseModel):
    title: str = "New Chat"

class ChatHistoryResponse(BaseModel):
    status: str
    chats: List[dict] # Summary of chats

class ChatSessionResponse(BaseModel):
    status: str
    chat: ChatSession
