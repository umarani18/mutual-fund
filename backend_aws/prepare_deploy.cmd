@echo off
setlocal enabledelayedexpansion

echo ===================================================
echo Preparing Backend for AWS Lambda Deployment
echo ===================================================

echo 1. Checking deployment package directory...
if not exist lambda_deploy (
    echo Directory not found. Creating 'lambda_deploy'...
    mkdir lambda_deploy
) else (
    echo Directory 'lambda_deploy' exists. Updating contents...
)

echo.
echo 2. Installing Linux-compatible dependencies...
echo (This is critical because Lambda runs on Linux, not Windows)
echo.

@REM rem Install Linux-compatible dependencies for Python 3.12
@REM echo.
@REM echo Installing Linux-compatible dependencies for Python 3.12...
@REM pip install -r requirements.txt --target lambda_deploy --platform manylinux2014_x86_64 --only-binary=:all: --implementation cp --python-version 3.12 --upgrade
@REM if errorlevel 1 (
@REM     echo ❌ FAIL: Could not install Linux dependencies.
@REM     exit /b 1
@REM )


:copy_files
echo.
echo Copying source code...
echo Copying main.py and sync handlers...
copy /Y main.py lambda_deploy\
copy /Y cron_handler.py lambda_deploy\
copy /Y cron_handler_secondary.py lambda_deploy\
copy /Y cron_handler_tertiary.py lambda_deploy\
copy /Y sync_jobs.py lambda_deploy\
copy /Y check_db_sync.py lambda_deploy\
if exist .env copy /Y .env lambda_deploy\

echo Copying directories...
if exist services xcopy /E /I /Y services lambda_deploy\services
if exist models xcopy /E /I /Y models lambda_deploy\models
if exist utils xcopy /E /I /Y utils lambda_deploy\utils
if exist agents xcopy /E /I /Y agents lambda_deploy\agents
if exist rag xcopy /E /I /Y rag lambda_deploy\rag
if exist analytics xcopy /E /I /Y analytics lambda_deploy\analytics

echo.
echo ===================================================
echo ✅ Backend packaged in 'lambda_deploy'
echo ===================================================
endlocal
