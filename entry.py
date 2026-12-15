"""单文件入口。朋友拿到这个 exe 双击即可。

两种角色：
  AppProxy.exe            → 起界面 + 确保守护在跑
  AppProxy.exe --daemon   → 只跑守护（不弹窗），供关窗后继续生效
"""
from __future__ import annotations

import sys

from app import shell

if __name__ == "__main__":
    if "--shutdown" in sys.argv:
        from app import runtime
        sys.exit(runtime.shutdown())
    if "--daemon" in sys.argv or "--tray" in sys.argv:
        from app import guard
        sys.exit(guard.main())
    elif "--browser" in sys.argv:
        # 用系统默认浏览器打开，绕开 WebView2 —— 用于判断是"服务问题"还是"渲染问题"
        from app import shell
        shell.open_in_browser()
    else:
        from app import shell
        shell.main(debug="--debug" in sys.argv)
