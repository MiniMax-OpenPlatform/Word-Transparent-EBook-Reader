@echo off
chcp 65001 >nul 2>&1
cls

echo ===================================
echo   Stealth Reader Launcher
echo ===================================
echo.

REM Check Python installation
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo ERROR: Python not found
    echo Please install Python 3.8+ from: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo [OK] Python found

REM Get current directory
set "CURRENT_DIR=%~dp0"

REM Check virtual environment
if "%VIRTUAL_ENV%"=="" (
    echo [INFO] Creating virtual environment...
    python -m venv "%CURRENT_DIR%venv"

    REM Activate virtual environment
    call "%CURRENT_DIR%venv\Scripts\activate.bat"

    echo [OK] Virtual environment created and activated

    REM Install dependencies
    echo [INFO] Installing dependencies...

    REM Upgrade pip
    echo   [1/4] Upgrading pip...
    pip install --upgrade pip setuptools wheel --quiet --disable-pip-version-check

    REM Try to install dependencies
    echo   [2/4] Installing PyQt6 and other dependencies...
    pip install -r "%CURRENT_DIR%requirements.txt" --quiet --disable-pip-version-check

    REM Check if successful
    if %errorlevel% neq 0 (
        echo   [WARNING] Installation failed, trying alternative...
        echo   [3/4] Upgrading pip to latest...
        pip install --upgrade pip --quiet --disable-pip-version-check

        echo   [4/4] Trying individual packages...
        pip install PyQt6 --quiet --disable-pip-version-check
        pip install requests --quiet --disable-pip-version-check
        pip install pyjwt --quiet --disable-pip-version-check
        pip install ebooklib --quiet --disable-pip-version-check
        pip install beautifulsoup4 --quiet --disable-pip-version-check

        REM Final check
        python -c "import PyQt6" >nul 2>&1
        if %errorlevel% neq 0 (
            echo.
            echo [ERROR] Dependencies installation failed!
            echo.
            echo Solutions:
            echo 1. Install Microsoft C++ Build Tools
            echo 2. Install Visual Studio Community (free)
            echo 3. Use conda: conda install -c conda-forge pyqt requests pyjwt ebooklib beautifulsoup4 -y
            echo 4. Try manual installation:
            echo    pip install --upgrade pip
            echo    pip install PyQt6 requests pyjwt ebooklib beautifulsoup4
            echo.
            pause
            exit /b 1
        )
    )

    echo [OK] Dependencies installed
) else (
    echo [OK] Already in virtual environment
)

echo.
echo Starting Stealth Reader...
echo.

REM Launch application
cd /d "%CURRENT_DIR%"
python main.py

echo.
echo Application exited
pause
