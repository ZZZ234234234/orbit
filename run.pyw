"""开机自启用：注册表启动项没法设工作目录，所以从同目录的脚本启动，sys.path 才找得到 orbit 包。"""
from orbit.main import main

main()
