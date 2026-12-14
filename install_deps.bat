@echo off
setlocal EnableDelayedExpansion
title LocalSprite v1.0.8 - Auto Setup (Python 3.11 + CUDA 12.8)
echo ============================================================
echo   LocalSprite v1.0.8 - Automatic Installer
echo ============================================================
echo.

set "PLUGIN_DIR=%~dp0"
set "MODELS_DIR=%USERPROFILE%\LocalSprite\models"
set "LORAS_DIR=%USERPROFILE%\LocalSprite\loras"
if not exist "%MODELS_DIR%" mkdir "%MODELS_DIR%"
if not exist "%LORAS_DIR%" mkdir "%LORAS_DIR%"

set "PYTHON_EXE="

if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
    set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    goto :FOUND_PYTHON
)

for /f "delims=" %%i in ('python -c "import sys; print(sys.executable)" 2^>nul') do (
    if exist "%%i" (
        echo %%i | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            set "PYTHON_EXE=%%i"
            goto :FOUND_PYTHON
        )
    )
)

echo [!] Python was not found on your PC.
echo [1/4] Downloading official Python 3.11.9 (64-bit)...
set "PY_INSTALLER=%TEMP%\python-3.11.9-amd64.exe"
curl.exe -L -o "%PY_INSTALLER%" "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
if errorlevel 1 (
    echo [ERROR] Failed to download Python installer. Check your internet connection.
    pause
    exit /b 1
)

echo.
echo [2/4] Installing Python 3.11.9 for your user account (no admin needed)...
"%PY_INSTALLER%" /passive InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0
if errorlevel 1 (
    echo [ERROR] Python installation failed or was cancelled.
    pause
    exit /b 1
)
del /f /q "%PY_INSTALLER%" >nul 2>&1

set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python installed, but executable was not found at expected path.
    pause
    exit /b 1
)

:FOUND_PYTHON
echo [OK] Using Python: "%PYTHON_EXE%"
echo %PYTHON_EXE%> "%PLUGIN_DIR%python_path.txt"
echo %PYTHON_EXE%> "%USERPROFILE%\LocalSprite\python_path.txt"

echo.
echo [3/4] Installing PyTorch (CUDA 12.8), Diffusers, NumPy, and Fast rembg...
"%PYTHON_EXE%" -m pip install --upgrade pip
"%PYTHON_EXE%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
"%PYTHON_EXE%" -m pip install -U diffusers transformers accelerate peft pillow numpy safetensors omegaconf rembg onnxruntime

echo.
echo [4/4] Pre-caching Smart BG models (silueta 43 MB + u2netp 4.7 MB)...
"%PYTHON_EXE%" -c "from rembg import new_session; new_session('silueta'); new_session('u2netp'); print('BG models ready!')"

echo.
echo ============================================================
echo   Verifying GPU Detection...
echo ============================================================
"%PYTHON_EXE%" -c "import torch; print('CUDA Available:', torch.cuda.is_available()); print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'None'); print('Compute Cap:', torch.cuda.get_device_capability(0) if torch.cuda.is_available() else 'N/A'); print('BF16 Supported:', torch.cuda.is_bf16_supported() if torch.cuda.is_available() else False)"
echo.
echo Setup complete! You can close this window and generate sprites in Aseprite.
pause
