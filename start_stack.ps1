# 造相工坊无图形启动包装（供纯英文 start_stack.bat 调用，避免批处理中文编码兼容问题）
$ErrorActionPreference = 'Continue'
$target = Join-Path $PSScriptRoot 'app\启动与清理.ps1'
& $target -Action start