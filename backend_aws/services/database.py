"""
Database service for user management using AWS DynamoDB
"""
import boto3
from botocore.exceptions import ClientError
from typing import Optional, Dict
from datetime import datetime
import os
import logging
import uuid

logger = logging.getLogger(__name__)

class DatabaseService:
    """Database service for managing users in DynamoDB"""
    
    def __init__(self, table_name: str = "FinChatUsers"):
        """Initialize DynamoDB service"""
        self.table_name = os.getenv("DYNAMODB_TABLE_NAME", table_name)
        self.region = os.getenv("AWS_REGION", "us-east-1")
        
        # Initialize DynamoDB resource
        is_debug = os.getenv("DEBUG", "False").lower() == "true"
        profile = os.getenv("AWS_PROFILE")
        is_lambda = os.getenv("AWS_LAMBDA_FUNCTION_NAME") is not None
        
        if is_debug and profile and not is_lambda:
            # If running locally with a profile
            session = boto3.Session(profile_name=profile)
            self.dynamodb = session.resource('dynamodb', region_name=self.region)
        else:
            # Running in Lambda or without a specific profile (uses default/role credentials)
            self.dynamodb = boto3.resource('dynamodb', region_name=self.region)
            
        self.table = self.dynamodb.Table(self.table_name)
        
        # We don't call init_database() because table creation is usually handled 
        # via Terraform/CloudFormation or AWS Console for stable environments.
    
    def create_user(self, fullname: str, email: str, password_hash: str) -> Optional[Dict]:
        """Create a new user in DynamoDB"""
        email_clean = email.lower().strip()
        created_at = datetime.utcnow().isoformat()
        
        try:
            # Check if user already exists (DynamoDB condition expression)
            # We use PutItem with an attribute_not_exists condition on the partition key (email)
            user_data = {
                'email': email_clean,
                'fullname': fullname,
                'password_hash': password_hash,
                'id': str(uuid.uuid4()),
                'created_at': created_at,
                'updated_at': created_at
            }
            
            self.table.put_item(
                Item=user_data,
                ConditionExpression='attribute_not_exists(email)'
            )
            
            logger.info(f"New user created in DynamoDB: {email_clean}")
            
            # Return cleaned user data (similar to SQLite implementation)
            return {
                'id': user_data['id'],
                'fullname': user_data['fullname'],
                'email': user_data['email'],
                'created_at': user_data['created_at']
            }
            
        except ClientError as e:
            if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
                logger.error(f"User with email {email_clean} already exists")
            else:
                logger.error(f"DynamoDB error creating user: {str(e)}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error creating user: {str(e)}")
            return None
    
    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get user by email (Partition Key)"""
        try:
            response = self.table.get_item(
                Key={'email': email.lower().strip()}
            )
            
            user = response.get('Item')
            if user:
                return {
                    'id': user['id'],
                    'fullname': user['fullname'],
                    'email': user['email'],
                    'password_hash': user['password_hash'],
                    'created_at': user['created_at']
                }
            return None
        except Exception as e:
            logger.error(f"Error fetching user from DynamoDB: {str(e)}")
            return None
    
    def get_user_by_id(self, user_id: str) -> Optional[Dict]:
        """
        Get user by ID. 
        Note: Since ID is not the partition key, this requires a Scan (inefficient) 
        or an ID-based GSI (recommended). For simplicity in this logic, we use email as primary.
        """
        try:
            # Simple implementation using Scan filter (Not efficient for large tables)
            # In production, create a GSI on the 'id' attribute.
            response = self.table.scan(
                FilterExpression=boto3.dynamodb.conditions.Key('id').eq(user_id)
            )
            items = response.get('Items', [])
            if items:
                user = items[0]
                return {
                    'id': user['id'],
                    'fullname': user['fullname'],
                    'email': user['email'],
                    'created_at': user['created_at']
                }
            return None
        except Exception as e:
            logger.error(f"Error searching user by ID in DynamoDB: {str(e)}")
            return None
    
    def email_exists(self, email: str) -> bool:
        """Check if email already exists"""
        user = self.get_user_by_email(email)
        return user is not None
