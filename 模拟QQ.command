#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
if [[ ! -x .lab/venv/bin/python || ! -f dist/astrbot_plugin_automaa.zip ]]; then
  print "请按 README 的本地开发步骤准备 .lab/venv 环境和插件 ZIP。"
  exit 1
fi
print '正在加载本机的 AstrBot 离线测试环境…'
umask 077
mkdir -p .lab/home .lab/tmp
exec /usr/bin/env -i HOME="$PWD/.lab/home" TMPDIR="$PWD/.lab/tmp/" PATH=/usr/bin:/bin LANG=en_US.UTF-8 .lab/venv/bin/python -I -B tools/onebot_lab.py --chat
