"""单文件入口。朋友拿到这个 exe 双击即可。

两种角色：
  AppProxy.exe            → 起界面 + 确保守护在跑
  AppProxy.exe --daemon   → 只跑守护（不弹窗），供关窗后继续生效
"""
from __future__ import annotations

import sys

from app import shell

if __name__ == "__main__":
    if "--daemon" in sys.argv or "--tray" in sys.argv:
        from app import guard
        guard.main()
    else:
        shell.main()
