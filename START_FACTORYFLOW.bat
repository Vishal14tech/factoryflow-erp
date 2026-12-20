@echo off
title FactoryFlow ERP
cd /d "%~dp0"

if not exist "app.py" (
    echo ERROR: app.py was not found.
    echo Please keep START_FACTORYFLOW.bat inside the factoryflow-erp folder.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo FactoryFlow ERP is not installed yet on this laptop.
    echo.
    echo Please open PowerShell in this folder and run these commands one by one:
    echo   py -m venv .venv
    echo   .venv\Scripts\Activate.ps1
    echo   python -m pip install --upgrade pip
    echo   pip install -r requirements.txt
    echo.
    echo After installation, double-click START_FACTORYFLOW.bat again.
    pause
    exit /b 1
)

echo Starting FactoryFlow ERP...
echo If the browser does not open automatically, open http://localhost:8501
echo Keep this window open while using the ERP.
echo Press Ctrl+C in this window to stop it.
echo.
".venv\Scripts\python.exe" -m streamlit run app.py
echo.
echo FactoryFlow ERP stopped.
pause
