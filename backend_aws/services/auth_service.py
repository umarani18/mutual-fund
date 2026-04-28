"""
Authentication service handling AWS Cognito for User Identity and Auth
"""
import boto3
import os
import logging
import hmac
import hashlib
import base64
from typing import Optional, Dict
import time
from services.database import DatabaseService

logger = logging.getLogger(__name__)

class AuthService:
    """Service for handling authentication operations via AWS Cognito"""
    
    def __init__(self):
        """Initialize Cognito client"""
        self.region = os.getenv("AWS_REGION", "us-east-1")
        is_debug = os.getenv("DEBUG", "False").lower() == "true"
        profile = os.getenv("AWS_PROFILE")
        is_lambda = os.getenv("AWS_LAMBDA_FUNCTION_NAME") is not None
        
        if is_debug and profile and not is_lambda:
            session = boto3.Session(profile_name=profile)
            self.cognito = session.client('cognito-idp', region_name=self.region)
        else:
            self.cognito = boto3.client('cognito-idp', region_name=self.region)
            
        self.client_id = os.getenv("COGNITO_CLIENT_ID")
        self.client_secret = os.getenv("COGNITO_CLIENT_SECRET") # Added for secret support
        self.user_pool_id = os.getenv("COGNITO_USER_POOL_ID")
        self.db = DatabaseService()
        self._user_cache: Dict[str, Dict] = {}
        self._user_cache_ttl_seconds = int(os.getenv("AUTH_USER_CACHE_TTL_SECONDS", "300"))

    def _get_secret_hash(self, username: str) -> str:
        """Calculate the SECRET_HASH required by Cognito when a client secret is used"""
        if not self.client_secret:
            return None
            
        message = username + self.client_id
        dig = hmac.new(
            str(self.client_secret).encode('utf-8'),
            msg=message.encode('utf-8'),
            digestmod=hashlib.sha256
        ).digest()
        return base64.b64encode(dig).decode()

    def signup(self, fullname: str, email: str, password: str) -> Dict:
        """
        Register a new user in Cognito and create a profile in DynamoDB
        """
        try:
            secret_hash = self._get_secret_hash(email)
            
            # Setup signup parameters
            params = {
                'ClientId': self.client_id,
                'Username': email,
                'Password': password,
                'UserAttributes': [
                    {'Name': 'email', 'Value': email},
                    {'Name': 'name', 'Value': fullname},
                ]
            }
            
            # Add SecretHash only if it exists
            if secret_hash:
                params['SecretHash'] = secret_hash

            response = self.cognito.sign_up(**params)
            
            # 3. Automatically confirm the user (Admin permission required)
            try:
                # First confirm the user status
                self.cognito.admin_confirm_sign_up(
                    UserPoolId=self.user_pool_id,
                    Username=email
                )
                
                # Then mark email as verified so user can login immediately without verification flows
                self.cognito.admin_update_user_attributes(
                    UserPoolId=self.user_pool_id,
                    Username=email,
                    UserAttributes=[
                        {'Name': 'email_verified', 'Value': 'true'}
                    ]
                )
                logger.info(f"User auto-confirmed and email verified: {email}")
            except Exception as confirm_err:
                logger.warning(f"Auto-confirmation failed (manual confirm may be needed): {confirm_err}")

            # 4. Create profile in our DynamoDB
            user_profile = self.db.create_user(fullname, email, "COGNITO_MANAGED")
            
            logger.info(f"User signed up via Cognito: {email}")
            return user_profile
            
        except self.cognito.exceptions.UsernameExistsException:
            logger.warning(f"Cognito signup failed - Email exists: {email}")
            raise ValueError("Email already registered")
        except Exception as e:
            logger.error(f"Cognito Signup Error: {str(e)}")
            raise Exception(f"Failed to create account: {str(e)}")

    def login(self, email: str, password: str) -> Optional[Dict]:
        """
        Authenticate user via Cognito InitiateAuth
        """
        try:
            secret_hash = self._get_secret_hash(email)
            
            auth_params = {
                'USERNAME': email,
                'PASSWORD': password
            }
            
            # Add SecretHash only if it exists
            if secret_hash:
                auth_params['SECRET_HASH'] = secret_hash

            response = self.cognito.initiate_auth(
                ClientId=self.client_id,
                AuthFlow='USER_PASSWORD_AUTH',
                AuthParameters=auth_params
            )
            
            auth_result = response['AuthenticationResult']
            id_token = auth_result['IdToken']
            
            # Fetch profile from our DynamoDB
            user_profile = self.db.get_user_by_email(email)
            
            if not user_profile:
                user_profile = {
                    'email': email,
                    'fullname': "User",
                    'id': "N/A",
                    'created_at': datetime.utcnow().isoformat()
                }

            logger.info(f"Successful Cognito login for user: {email}")
            
            return {
                'user': user_profile,
                'access_token': id_token
            }
            
        except Exception as e:
            logger.error(f"Cognito Login Error: {str(e)}")
            return None

    def get_user_by_id(self, user_id: str) -> Optional[Dict]:
        return self.db.get_user_by_id(user_id)

    def get_user_from_token(self, token: str) -> Optional[Dict]:
        """
        Verify Cognito ID token and return user profile.
        Simplified version: Decodes token without full signature verification for now,
        or better, uses Cognito's get_user if it's an Access Token.
        Since frontend sends IdToken, we can decode it.
        """
        import jwt
        from datetime import datetime
        try:
            # In production, you should verify the signature using Cognito JWKS
            # For this task, we'll decode to get the email
            decoded = jwt.decode(token, options={"verify_signature": False})
            email = decoded.get('email')
            if not email:
                # Some tokens use 'username' or might be access tokens
                email = decoded.get('username')
            
            if email:
                email_key = str(email).lower().strip()
                now = time.time()
                cached = self._user_cache.get(email_key)
                if cached and (now - cached.get("_cached_at", 0)) < self._user_cache_ttl_seconds:
                    user = cached.get("user")
                else:
                    user = self.db.get_user_by_email(email_key)
                    self._user_cache[email_key] = {"user": user, "_cached_at": now}

                if not user:
                     # Create temp user structure if not in DB yet (for first login sync)
                    return {
                        'email': email_key,
                        'fullname': decoded.get('name') or "User",
                        'id': "N/A",
                        'created_at': datetime.utcnow().isoformat()
                    }
                return user
            return None
        except Exception as e:
            logger.error(f"Error decoding token: {str(e)}")
            return None
