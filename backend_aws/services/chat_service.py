import boto3
from botocore.exceptions import ClientError
from typing import Optional, Dict, List
from datetime import datetime
import time
import os
import logging
import uuid
from decimal import Decimal
from boto3.dynamodb.conditions import Key
from models.chat import ChatMessage, ChatSession

logger = logging.getLogger(__name__)

class ChatService:
    """Service for managing chat history in DynamoDB"""
    
    def __init__(self):
        """Initialize DynamoDB service"""
        self.table_name = "mfChatHistory"
        self.region = os.getenv("AWS_REGION", "us-east-1")
        
        is_debug = os.getenv("DEBUG", "False").lower() == "true"
        profile = os.getenv("AWS_PROFILE")
        is_lambda = os.getenv("AWS_LAMBDA_FUNCTION_NAME") is not None
        
        if is_debug and profile and not is_lambda:
            session = boto3.Session(profile_name=profile)
            self.dynamodb = session.resource('dynamodb', region_name=self.region)
        else:
            self.dynamodb = boto3.resource('dynamodb', region_name=self.region)
            
        self.table = self.dynamodb.Table(self.table_name)

    def _convert_floats(self, obj):
        """Recursively convert floats to Decimals for DynamoDB"""
        if isinstance(obj, float):
            return Decimal(str(obj))
        if isinstance(obj, dict):
            return {k: self._convert_floats(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._convert_floats(i) for i in obj]
        return obj

    def _convert_decimals(self, obj):
        """Recursively convert Decimals back to floats for FastAPI/JSON serialization"""
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, dict):
            return {k: self._convert_decimals(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._convert_decimals(i) for i in obj]
        return obj
    
    def create_chat(self, user_id: str, title: str) -> Dict:
        """Create a new chat session for a user"""
        now = datetime.utcnow().isoformat()
        
        chat_data = {
            'UserId': user_id,       # Partition Key (from screenshot)
            'Timestamp': now,        # Sort Key (from screenshot)
            'chatId': str(uuid.uuid4()), # Attribute
            'title': title,
            'messages': [],
            'created_at': now,
            'updated_at': now
        }
        
        try:
            self.table.put_item(Item=chat_data)
            logger.info(f"Created new chat {chat_data['chatId']} for user {user_id}")
            return chat_data
        except Exception as e:
            logger.error(f"Error creating chat: {str(e)}")
            raise e

    def get_user_chats(self, user_id: str, include_messages: bool = False, limit: int = 500) -> List[Dict]:
        """Get chat sessions for a user, optimized for chat-list view."""
        try:
            t0 = time.perf_counter()

            query_kwargs = {
                "KeyConditionExpression": Key('UserId').eq(user_id),
                "ScanIndexForward": False,  # newest first, server-side
                "Limit": max(1, int(limit)),
            }

            # Avoid loading full message arrays for chat list page.
            if not include_messages:
                query_kwargs["ProjectionExpression"] = "UserId, #ts, chatId, title, created_at, updated_at"
                query_kwargs["ExpressionAttributeNames"] = {"#ts": "Timestamp"}

            response = self.table.query(**query_kwargs)
            chats = response.get('Items', [])
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info(f"Chat list query fetched {len(chats)} items in {elapsed_ms:.1f}ms (include_messages={include_messages})")
            return self._convert_decimals(chats)
        except Exception as e:
            logger.error(f"Error fetching user chats: {str(e)}")
            return []

    def get_chat_session(self, user_id: str, timestamp: str) -> Optional[Dict]:
        """Get a specific chat session for a user using their ID and the chat Creation Timestamp"""
        try:
            response = self.table.get_item(
                Key={
                    'UserId': user_id,
                    'Timestamp': timestamp
                }
            )
            item = response.get('Item')
            return self._convert_decimals(item) if item else None
        except Exception as e:
            logger.error(f"Error fetching chat session: {str(e)}")
            return None

    def add_message(self, user_id: str, timestamp: str, message: ChatMessage) -> bool:
        """Add a message to an existing chat session"""
        now = datetime.utcnow().isoformat()
        D = message.dict()
        message_dict = self._convert_floats(D)
        
        # Log to confirm recommendations are actually in the dict we are saving
        has_recs = "Yes" if message_dict.get('recommendations') else "No"
        logger.info(f"Saving message to history. Has Recommendations: {has_recs}")
        
        try:
            # We use update_item to append to the messages list and update updated_at
            self.table.update_item(
                Key={
                    'UserId': user_id,
                    'Timestamp': timestamp
                },
                UpdateExpression="SET messages = list_append(if_not_exists(messages, :empty_list), :msg), updated_at = :now",
                ExpressionAttributeValues={
                    ':msg': [message_dict],
                    ':now': now,
                    ':empty_list': []
                },
                ReturnValues="UPDATED_NEW"
            )
            return True
        except Exception as e:
            logger.error(f"Error adding message to chat at {timestamp}: {str(e)}")
            return False

    def delete_chat(self, user_id: str, timestamp: str) -> bool:
        """Delete a chat session"""
        try:
            self.table.delete_item(
                Key={
                    'UserId': user_id,
                    'Timestamp': timestamp
                }
            )
            return True
        except Exception as e:
            logger.error(f"Error deleting chat at {timestamp}: {str(e)}")
            return False

    def delete_all_user_chats(self, user_id: str) -> bool:
        """Delete all chat sessions for a specific user"""
        try:
            # First, fetch all chat IDs (Timestamps)
            chats = self.get_user_chats(user_id)
            if not chats:
                return True
            
            # DynamoDB batch_writer can handle multiple deletes efficiently
            with self.table.batch_writer() as batch:
                for chat in chats:
                    batch.delete_item(
                        Key={
                            'UserId': user_id,
                            'Timestamp': chat['Timestamp']
                        }
                    )
            logger.info(f"Deleted all {len(chats)} chats for user {user_id}")
            return True
        except Exception as e:
            logger.error(f"Error deleting all chats for {user_id}: {str(e)}")
            return False
