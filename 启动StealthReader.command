#!/bin/bash

# 获取脚本所在目录
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

echo "==================================="
echo "  Stealth Reader 启动器"
echo "==================================="
echo ""

# 检查Python3是否安装
if ! command -v python3 &> /dev/null; then
    echo "错误: 未找到 Python3"
    echo "请先安装 Python3: https://www.python.org/downloads/"
    echo ""
    read -p "按任意键退出..."
    exit 1
fi

echo "✓ 找到 Python3"

# 检查是否在虚拟环境中
if [[ "$VIRTUAL_ENV" == "" ]]; then
    echo "ℹ 创建虚拟环境..."
    python3 -m venv "$DIR/venv"

    # 激活虚拟环境
    source "$DIR/venv/bin/activate"

    echo "✓ 虚拟环境已创建并激活"

    # 安装依赖
    echo "ℹ 安装依赖包..."

    # 升级pip和setuptools
    echo "  → 升级 pip..."
    pip install --upgrade pip setuptools wheel --quiet

    # 尝试安装依赖
    echo "  → 安装 PyQt6 和其他依赖..."
    pip install -r "$DIR/requirements.txt" --quiet

    # 如果失败，尝试替代方案
    if [ $? -ne 0 ]; then
        echo "  ⚠ 依赖安装失败，尝试替代方案..."
        echo "  → 升级 pip 到最新版..."
        pip install --upgrade pip --quiet

        echo "  → 尝试逐个安装依赖..."
        pip install PyQt6 --quiet
        pip install requests --quiet
        pip install pyjwt --quiet
        pip install ebooklib --quiet
        pip install beautifulsoup4 --quiet

        # 如果还是失败，尝试conda
        if [ $? -ne 0 ] && command -v conda &> /dev/null; then
            echo "  ⚠ 尝试使用 conda 安装..."
            conda install -c conda-forge pyqt requests pyjwt ebooklib beautifulsoup4 -y --quiet
        fi

        # 最后检查关键依赖是否安装成功
        if ! python3 -c "import PyQt6" 2>/dev/null; then
            echo ""
            echo "✗ 依赖安装失败！"
            echo ""
            echo "请尝试以下解决方案："
            echo "1. 安装 Xcode Command Line Tools:"
            echo "   xcode-select --install"
            echo ""
            echo "2. 使用 Homebrew 安装 Python:"
            echo "   brew install python"
            echo ""
            echo "3. 手动安装依赖:"
            echo "   pip install --upgrade pip"
            echo "   pip install PyQt6 requests pyjwt ebooklib beautifulsoup4"
            echo ""
            echo "详细说明请查看: 使用说明.txt -> 常见问题"
            echo ""
            read -p "按任意键退出..."
            exit 1
        fi
    fi

    echo "✓ 依赖安装完成"
else
    echo "✓ 已在虚拟环境中"
fi

echo ""
echo "正在启动 Stealth Reader..."
echo ""

# 启动应用
cd "$DIR"
python3 main.py

echo ""
echo "应用已退出"
read -p "按任意键退出..."
