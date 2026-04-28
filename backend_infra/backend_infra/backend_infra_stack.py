import os

from aws_cdk import (
    Stack,
    aws_lambda as _lambda,
    aws_apigateway as apigw,
    Duration,
    CfnOutput,
)
from constructs import Construct


REQUIRED_ENV_VARS = (
    "GROQ_API_KEY",
    "HF_TOKEN",
    "PINECONE_API_KEY",
    "PINECONE_INDEX_NAME",
    "PINECONE_ENVIRONMENT",
    "AMFI_TABLE_NAME",
    "DYNAMODB_TABLE_NAME",
    "COGNITO_USER_POOL_ID",
    "COGNITO_CLIENT_ID",
    "COGNITO_CLIENT_SECRET",
)


def _build_env_vars() -> dict:
    missing = [k for k in REQUIRED_ENV_VARS if not os.environ.get(k)]
    if missing:
        raise RuntimeError(
            "Missing required environment variables for CDK synth: "
            + ", ".join(missing)
            + ". Set them in your shell or in backend_infra/.env before running cdk."
        )

    return {
        "GROQ_API_KEY": os.environ["GROQ_API_KEY"],
        "HF_TOKEN": os.environ["HF_TOKEN"],
        "PINECONE_API_KEY": os.environ["PINECONE_API_KEY"],
        "PINECONE_INDEX_NAME": os.environ["PINECONE_INDEX_NAME"],
        "PINECONE_ENVIRONMENT": os.environ["PINECONE_ENVIRONMENT"],
        "AMFI_TABLE_NAME": os.environ["AMFI_TABLE_NAME"],
        "DYNAMODB_TABLE_NAME": os.environ["DYNAMODB_TABLE_NAME"],
        "COGNITO_USER_POOL_ID": os.environ["COGNITO_USER_POOL_ID"],
        "COGNITO_CLIENT_ID": os.environ["COGNITO_CLIENT_ID"],
        "COGNITO_CLIENT_SECRET": os.environ["COGNITO_CLIENT_SECRET"],
        "AMFI_BOTO_MAX_POOL_CONNECTIONS": os.environ.get("AMFI_BOTO_MAX_POOL_CONNECTIONS", "80"),
        "AMFI_METRIC_SYNC_MAX_WORKERS": os.environ.get("AMFI_METRIC_SYNC_MAX_WORKERS", "20"),
        "AMFI_METRIC_SYNC_CHUNK_SIZE": os.environ.get("AMFI_METRIC_SYNC_CHUNK_SIZE", "300"),
        "AMFI_CATEGORY_SYNC_MAX_WORKERS": os.environ.get("AMFI_CATEGORY_SYNC_MAX_WORKERS", "40"),
        "AMFI_PARTITION_WAIT_TIMEOUT_SECONDS": os.environ.get("AMFI_PARTITION_WAIT_TIMEOUT_SECONDS", "300"),
        "AMFI_PARTITION_WAIT_POLL_SECONDS": os.environ.get("AMFI_PARTITION_WAIT_POLL_SECONDS", "20"),
    }


class BackendInfraStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        env_vars = _build_env_vars()

        # Define the Lambda Function
        # This points to the pre-packaged deployment folder in backend_aws/lambda_deploy
        # and names the function 'mf-backend' as requested.
        my_function = _lambda.Function(
            self, "MFBackendHandler",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset("../backend_aws/lambda_deploy"),
            handler="main.handler",
            function_name="mf-backend-v2",
            timeout=Duration.seconds(30),
            memory_size=512,
            environment=env_vars
        )

        # Grant Permissions to existing Tables
        # We import them by name because they were created outside this stack
        from aws_cdk import aws_dynamodb as ddb
        from aws_cdk import aws_iam as iam

        table_nav = ddb.Table.from_table_name(self, "NavTable", "mfAmfiNav")
        table_chat = ddb.Table.from_table_name(self, "ChatTable", "mfChatHistory")
        table_users = ddb.Table.from_table_name(self, "UsersTable", "MfChatUsers")

        # Explicitly grant access to table AND indexes for mfAmfiNav
        # "grant_full_access" sometimes misses indexes on imported tables
        my_function.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:*"],
            resources=[
                table_nav.table_arn,
                f"{table_nav.table_arn}/index/*"
            ]
        ))
        table_chat.grant_read_write_data(my_function)
        table_users.grant_read_write_data(my_function)

        # Grant permissions to manage Cognito users (for auto-confirmation)
        my_function.add_to_role_policy(iam.PolicyStatement(
            actions=[
                "cognito-idp:AdminConfirmSignUp",
                "cognito-idp:AdminUpdateUserAttributes"
            ],
            resources=[f"arn:aws:cognito-idp:{self.region}:{self.account}:userpool/{env_vars['COGNITO_USER_POOL_ID']}"]
        ))

        # Define API Gateway
        api = apigw.LambdaRestApi(
            self, "MFBackendApi",
            handler=my_function,
            proxy=True,
            default_cors_preflight_options={
                "allow_origins": apigw.Cors.ALL_ORIGINS,
                "allow_methods": apigw.Cors.ALL_METHODS,
                "allow_headers": ["Content-Type", "X-Amz-Date", "Authorization", "X-Api-Key", "X-Amz-Security-Token", "X-Amz-User-Agent", "X-Requested-With"],
            }
        )

        # Add CORS headers to Gateway Responses (Important for 4xx/5xx errors)
        api.add_gateway_response("CorsValidationFailure",
            type=apigw.ResponseType.DEFAULT_4_XX,
            response_headers={
                "Access-Control-Allow-Origin": "'*'",
                "Access-Control-Allow-Headers": "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'",
                "Access-Control-Allow-Methods": "'OPTIONS,GET,PUT,POST,DELETE'",
            }
        )
        api.add_gateway_response("CorsValidationFailure5xx",
            type=apigw.ResponseType.DEFAULT_5_XX,
            response_headers={
                "Access-Control-Allow-Origin": "'*'",
                "Access-Control-Allow-Headers": "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'",
                "Access-Control-Allow-Methods": "'OPTIONS,GET,PUT,POST,DELETE'",
            }
        )

        # ===================================
        # DAILY SCHEDULED SYNC (EventBridge)
        # ===================================
        from aws_cdk import aws_events as events
        from aws_cdk import aws_events_targets as targets

        # 1. Define the Cron Lambda (Shares the same code and env)
        cron_function = _lambda.Function(
            self, "MFCronSyncHandler",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset("../backend_aws/lambda_deploy"),
            handler="cron_handler.handler",
            function_name="mf-cron-sync-primary-v3",
            timeout=Duration.minutes(15), # Increased to 15m for full 14k universe sync
            memory_size=1536,
            environment=env_vars,
        )

        cron_function_secondary = _lambda.Function(
            self, "MFCronSyncHandlerSecondary",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset("../backend_aws/lambda_deploy"),
            handler="cron_handler_secondary.handler",
            function_name="mf-cron-sync-secondary-v3",
            timeout=Duration.minutes(15),
            memory_size=1536,
            environment=env_vars
        )

        cron_function_tertiary = _lambda.Function(
            self, "MFCronSyncHandlerTertiary",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset("../backend_aws/lambda_deploy"),
            handler="cron_handler_tertiary.handler",
            function_name="mf-cron-sync-tertiary-v3",
            timeout=Duration.minutes(15),
            memory_size=1536,
            environment=env_vars
        )

        # 2. Grant Permissions (same as API lambda)
        table_nav.grant_read_write_data(cron_function)
        table_nav.grant_read_write_data(cron_function_secondary)
        table_nav.grant_read_write_data(cron_function_tertiary)
        cron_function.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:*"],
            resources=[table_nav.table_arn, f"{table_nav.table_arn}/index/*"]
        ))
        cron_function_secondary.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:*"],
            resources=[table_nav.table_arn, f"{table_nav.table_arn}/index/*"]
        ))
        cron_function_tertiary.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:*"],
            resources=[table_nav.table_arn, f"{table_nav.table_arn}/index/*"]
        ))

        # 3. Create staggered rules so the three sync Lambdas do not run in parallel.
        primary_rule = events.Rule(
            self, "DailySyncRulePrimary",
            schedule=events.Schedule.cron(minute="30", hour="18"),
            description="Trigger primary AMFI sync at 12:00 AM IST (18:30 UTC)"
        )
        primary_rule.add_target(targets.LambdaFunction(cron_function))

        secondary_rule = events.Rule(
            self, "DailySyncRuleSecondary",
            schedule=events.Schedule.cron(minute="45", hour="18"),
            description="Trigger secondary AMFI sync at 12:15 AM IST (18:45 UTC)"
        )
        secondary_rule.add_target(targets.LambdaFunction(cron_function_secondary))

        tertiary_rule = events.Rule(
            self, "DailySyncRuleTertiary",
            schedule=events.Schedule.cron(minute="0", hour="19"),
            description="Trigger tertiary AMFI sync at 12:30 AM IST (19:00 UTC)"
        )
        tertiary_rule.add_target(targets.LambdaFunction(cron_function_tertiary))

        # Output the API URL
        CfnOutput(
            self, "ApiUrl",
            value=api.url,
            description="The URL of the API Gateway"
        )
