#!/bin/bash
# 生成 macOS 和 Windows 平台所需的图标
# 用法：./generate-icons.sh [输入文件]
# 默认输入文件：app-icon.svg

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INPUT_FILE="${1:-$SCRIPT_DIR/app-icon.svg}"
OUTPUT_DIR="$SCRIPT_DIR"

echo "📦 开始生成图标..."
echo "   输入：$INPUT_FILE"
echo "   输出：$OUTPUT_DIR"

# 检查输入文件是否存在
if [ ! -f "$INPUT_FILE" ]; then
    echo "❌ 错误：输入文件不存在：$INPUT_FILE"
    exit 1
fi

cd "$SCRIPT_DIR"

# 清理旧的图标文件（仅 macOS 和 Windows 相关）
echo "🧹 清理旧图标文件..."
rm -f icon.icns icon.ico icon.png
rm -f 32x32.png 64x64.png 128x128.png 128x128@2x.png
rm -f Square*.png StoreLogo.png
rm -rf android ios

# 使用 Tauri 生成图标
echo "🎨 生成新图标..."
cargo tauri icon "$INPUT_FILE" --output "$OUTPUT_DIR"

# 清理不需要的平台图标
echo " 移除不需要的平台图标..."
rm -rf "$OUTPUT_DIR/android" "$OUTPUT_DIR/ios"

echo "✅ 图标生成完成！"
echo ""
echo "📁 生成的文件:"
ls -la "$OUTPUT_DIR"/*.icns "$OUTPUT_DIR"/*.ico "$OUTPUT_DIR"/*.png 2>/dev/null | awk '{print "   " $NF " (" $5 " bytes)"}'
