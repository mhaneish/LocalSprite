@echo off
setlocal
title LocalSprite v1.0.8 - Open-License Model Downloader
echo ============================================================
echo   LocalSprite v1.0.8 - Official Model Downloader
echo ============================================================
echo.
echo All downloads come directly from Hugging Face under open
echo licenses (CreativeML Open RAIL++-M / Apache 2.0) and
echo automatically resume if interrupted:
echo.
echo   [1] DreamShaper XL Lightning SFW (~6.9 GB, OpenRAIL++) + Pixel Art LoRAs
echo       (Recommended: 2D-friendly, fast 6-step DPM++ SDE Karras)
echo.
echo   [2] SDXL Base 1.0 (~6.9 GB, OpenRAIL++) + Pixel Art LoRAs + LCM-LoRA
echo       (Standard generalist SDXL base model)
echo.
echo   [3] Download ALL Models & LoRAs (~14.5 GB total)
echo.
echo   [4] Download Pixel Art LoRAs Only (~750 MB)
echo.

set "CHOICE=1"
set /p "CHOICE=Enter choice [1-4] (default 1): "

set "MODELS_DIR=%USERPROFILE%\LocalSprite\models"
set "LORAS_DIR=%USERPROFILE%\LocalSprite\loras"
if not exist "%MODELS_DIR%" mkdir "%MODELS_DIR%"
if not exist "%LORAS_DIR%" mkdir "%LORAS_DIR%"

if "%CHOICE%"=="1" goto :DL_DREAMSHAPER
if "%CHOICE%"=="2" goto :DL_SDXL
if "%CHOICE%"=="3" goto :DL_ALL
if "%CHOICE%"=="4" goto :DL_LORAS
goto :DL_DREAMSHAPER

:DL_DREAMSHAPER
echo.
echo [Model] Downloading DreamShaper XL Lightning SFW (OpenRAIL++)...
curl.exe -L -C - --progress-bar -o "%MODELS_DIR%\DreamShaperXL_Lightning-SFW.safetensors" "https://huggingface.co/Lykon/dreamshaper-xl-lightning/resolve/main/DreamShaperXL_Lightning-SFW.safetensors"
if errorlevel 1 (
    echo [ERROR] Download interrupted. Run this again to resume.
    pause
    exit /b 1
)
goto :DL_LORAS

:DL_SDXL
echo.
echo [Model] Downloading SDXL Base 1.0 (OpenRAIL++)...
curl.exe -L -C - --progress-bar -o "%MODELS_DIR%\sd_xl_base_1.0.safetensors" "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors"
if errorlevel 1 (
    echo [ERROR] Download interrupted. Run this again to resume.
    pause
    exit /b 1
)
goto :DL_LORAS

:DL_ALL
echo.
echo [1/2] Downloading DreamShaper XL Lightning SFW (OpenRAIL++)...
curl.exe -L -C - --progress-bar -o "%MODELS_DIR%\DreamShaperXL_Lightning-SFW.safetensors" "https://huggingface.co/Lykon/dreamshaper-xl-lightning/resolve/main/DreamShaperXL_Lightning-SFW.safetensors"
if errorlevel 1 (
    echo [ERROR] Download interrupted. Run this again to resume.
    pause
    exit /b 1
)
echo.
echo [2/2] Downloading SDXL Base 1.0 (OpenRAIL++)...
curl.exe -L -C - --progress-bar -o "%MODELS_DIR%\sd_xl_base_1.0.safetensors" "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors"
if errorlevel 1 (
    echo [ERROR] Download interrupted. Run this again to resume.
    pause
    exit /b 1
)
goto :DL_LORAS

:DL_LORAS
echo.
echo [LoRA 1/3] Checking/Downloading Pixel Art XL LoRA...
curl.exe -L -C - --progress-bar -o "%LORAS_DIR%\pixel-art-xl.safetensors" "https://huggingface.co/nerijs/pixel-art-xl/resolve/main/pixel-art-xl.safetensors"

echo.
echo [LoRA 2/3] Checking/Downloading CC0 Pixel Art Sprite LoRA...
curl.exe -L -C - --progress-bar -o "%LORAS_DIR%\pixel-art-sdxl-lora.safetensors" "https://huggingface.co/unsupervised-abdullah/pixel-art-sdxl-lora/resolve/main/pytorch_lora_weights.safetensors"

echo.
echo [LoRA 3/3] Checking/Downloading SDXL LCM-LoRA (for SDXL Base Turbo Mode)...
curl.exe -L -C - --progress-bar -o "%LORAS_DIR%\lcm-lora-sdxl.safetensors" "https://huggingface.co/latent-consistency/lcm-lora-sdxl/resolve/main/pytorch_lora_weights.safetensors"

echo.
echo ============================================================
echo   All selected downloads complete!
echo ============================================================
echo Models saved to: %MODELS_DIR%
echo LoRAs saved to:  %LORAS_DIR%
echo.
echo Click 'Refresh Lists' in the Models tab inside Aseprite to select your new model!
pause
