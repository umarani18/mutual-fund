@echo off
setlocal

rem 1. Move to script directory
cd /d "%~dp0"

rem 2. Activate Virtual Environment (created by cdk init)
if exist .venv\Scripts\activate.bat (
    call .venv\Scripts\activate.bat
) else (
    echo Virtual environment not found. Please run 'cdk init app --language python' first if not done.
    exit /b 1
)

rem 3. Set your AWS Profile (CHANGE THIS to your profile name)
set PROFILE=finchat-user
set AWS_PROFILE=%PROFILE%
set AWS_SDK_LOAD_CONFIG=1

:: 3.1 Aggressively clear any environmental session variables
set AWS_ACCESS_KEY_ID=
set AWS_SECRET_ACCESS_KEY=
set AWS_SESSION_TOKEN=
set AWS_SECURITY_TOKEN=

echo.
echo === Validating AWS Session for Profile: %PROFILE% ===
aws sts get-caller-identity --profile %PROFILE% --no-cli-pager
if errorlevel 1 (
    echo.
    echo ❌ ERROR: Your SSO session has expired or is invalid.
    echo Please run: aws sso login --profile %PROFILE%
    exit /b 1
)

echo === Deploying... ===

rem 4. Check Login (Generic check, works for SSO and standard IAM User)
aws sts get-caller-identity --profile %PROFILE% >nul 2>&1
if errorlevel 1 (
    echo Not logged in. Attempting login...
    aws sso login --profile %PROFILE%
    if errorlevel 1 (
        echo Login failed or profile not configured for SSO.
        exit /b 1
    )
)

rem 5. Run CDK Deploy
echo.
echo === Running CDK Deploy ===

:: 5.1 Temporarily hide the 'credentials' file to prevent CDK from finding expired 'default' profile
if exist "%USERPROFILE%\.aws\credentials" (
    echo [System] Temporarily hiding credentials file to avoid credential collision...
    move "%USERPROFILE%\.aws\credentials" "%USERPROFILE%\.aws\credentials.temp" >nul
)

:: 5.2 Execute CDK
cdk deploy --all --require-approval never --profile %PROFILE%

:: 5.3 Restore the 'credentials' file
if exist "%USERPROFILE%\.aws\credentials.temp" (
    echo [System] Restoring credentials file...
    move "%USERPROFILE%\.aws\credentials.temp" "%USERPROFILE%\.aws\credentials" >nul
)

rem 6. Cleanup
if defined VIRTUAL_ENV call deactivate
endlocal
