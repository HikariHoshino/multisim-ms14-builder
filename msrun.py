"""调 Multisim 自动化接口的公共入口：32 位 PowerShell、英文临时路径、事后清理残留进程。

部分中文文件名会让接口抛 AccessViolationException，PowerShell 直接崩溃，脚本里的清理段来不及执行，
留下无窗口的 multisim.exe /SimServer 进程。所以这里先把输入文件复制成英文名，运行结束后再由 Python
把本次运行期间新出现的 multisim.exe 全部关掉（运行前已有的进程，即用户自己开着的窗口，一个也不碰）。
"""
import os
import re
import shutil
import subprocess
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"


def ascii_dir():
    """新建一个路径只含英文字符的临时目录。"""
    base = tempfile.gettempdir()
    if not base.isascii():
        base = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "ms14gen_tmp")
        os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(dir=base)


def ascii_copy(path, name="circuit.ms14"):
    """把文件复制到英文临时目录，返回副本路径。"""
    dst = os.path.join(ascii_dir(), name)
    shutil.copyfile(path, dst)
    return dst


def multisim_pids():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq multisim.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="replace").stdout
    return {int(p) for p in re.findall(r'"multisim\.exe","(\d+)"', out, re.I)}


def run_ps(script, *args, timeout=300):
    """用 32 位 PowerShell 运行本目录下的脚本，返回 CompletedProcess；结束后清理本次新增的 Multisim 进程。"""
    before = multisim_pids()
    try:
        return subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               os.path.join(HERE, script), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    finally:
        # 仿真服务进程（/SimServer）会晚一两秒才出现，查两轮
        for _ in range(2):
            for pid in multisim_pids() - before:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            time.sleep(2)
