@echo off
chcp 65001 >nul
cls

echo ===================================
echo   Stealth Reader 启动器
echo ===================================
echo.

REM 检查Python是否安装
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo 错误: 未找到 Python
    echo 请先安装 Python: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo ✓ 找到 Python

REM 获取当前目录
set "CURRENT_DIR=%~dp0"

REM 检查是否在虚拟环境中
if "%VIRTUAL_ENV%"=="" (
    echo ℹ 创建虚拟环境...
    python -m venv "%CURRENT_DIR%venv"

    REM 激活虚拟环境
    call "%CURRENT_DIR%venv\Scripts\activate.bat"

    echo ✓ 虚拟环境已创建并激活

    REM 安装依赖
    echo ℹ 安装依赖包...

    REM 升级pip和setuptools
    echo   → 升级 pip...
    pip install --upgrade pip setuptools wheel --quiet

    REM 尝试安装依赖
    echo   → 安装 PyQt6 和其他依赖...
    pip install -r "%CURRENT_DIR%requirements.txt" --quiet

    REM 检查是否成功
    if %errorlevel% neq 0 (
        echo   ⚠ 依赖安装失败，尝试替代方案...
        echo   → 升级 pip 到最新版...
        pip install --upgrade pip --quiet

        echo   → 尝试逐个安装依赖...
        pip install PyQt6 --quiet
        pip install requests --quiet
        pip install pyjwt --quiet
        pip install ebooklib --quiet
        pip install beautifulsoup4 --quiet

        REM 如果还是失败，尝试conda
        python -c "import PyQt6" >nul 2>&1
        if %errorlevel% neq 0 (
            echo.
            echo ✗ 依赖安装失败！
            echo.
            echo 请尝试以下解决方案：
            echo 1. 安装 Microsoft C++ Build Tools
            echo 2. 安装 Visual Studio Community（免费）
            echo 3. 手动安装依赖:
            echo    pip install --upgrade pip
            echo    pip install PyQt6 requests pyjwt ebooklib beautifulsoup4
            echo.
            echo 详细说明请查看: 使用说明.txt -^> 常见问题
            echo.
            pause
            exit /b 1
        )
    )

    echo ✓ 依赖安装完成
) else (
    echo ✓ 已在虚拟环境中
)

echo.
echo 正在启动 Stealth Reader...
echo.

REM 启动应用
cd /d "%CURRENT_DIR%"
python main.py

echo.
echo 应用已退出
pause
