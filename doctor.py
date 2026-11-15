"""环境自检：每次开始任务先跑一次。逐行打印 通过 / 失败 / 提醒，最后一行以“结论：”开头。

用法：python doctor.py                 只检查
      python doctor.py --kill-orphans  另外关掉残留的 Multisim 仿真服务进程（父进程已不在的 /SimServer）
退出码 0 = 可以用 build.py、netcheck.py；1 = 有“失败”项，照提示处理或告诉用户。
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def multisim_processes():
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='multisim.exe'\" | "
          "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    if not out:
        return []
    r = json.loads(out)
    return r if isinstance(r, list) else [r]


def main(kill):
    fail = []

    def report(ok, text, level="失败"):
        print(("通过：" if ok else level + "：") + text)
        if not ok and level == "失败":
            fail.append(text)

    if os.name != "nt":
        report(False, "本工具只能在 Windows 上运行")
        print("结论：环境不可用")
        return 1
    import winreg
    report(sys.version_info >= (3, 8), "Python %d.%d（需要 3.8 以上）" % sys.version_info[:2])
    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "MultisimInterface.MultisimApp").Close()
        report(True, "Multisim 自动化接口已注册")
    except OSError:
        report(False, "Multisim 自动化接口没注册：需要安装 NI Multisim 14.3")
    import msrun
    report(os.path.exists(msrun.PS32), "32 位 PowerShell：" + msrun.PS32)
    import build
    report(build.sha256(os.path.join(HERE, "base.ms14")) == build.BASE_SHA256,
           "base.ms14 与仓库版本一致（不一致时运行 git checkout -- base.ms14）")
    try:
        import PIL  # noqa: F401
        report(True, "Pillow（figure.py image 导电路图要用）")
    except ImportError:
        report(False, "没有 Pillow：导电路图（figure.py image）用不了，其余功能不受影响。"
                      "可以换一个装了 Pillow 的 Python 运行 figure.py", "提醒")
    try:
        import win32com.client  # noqa: F401
        import figure
        srv = figure.word_server()
        report("WINWORD.EXE" in srv.upper(), "Word.Application 指向 Microsoft Word（%s）" % (srv or "未注册"), "提醒")
    except ImportError:
        report(False, "没有 pywin32：插报告（figure.py insert）用不了，其余功能不受影响", "提醒")
    procs = multisim_processes()
    alive = {p["ProcessId"] for p in procs}
    orphans = [p for p in procs if "/SimServer" in (p.get("CommandLine") or "") and p["ParentProcessId"] not in alive]
    mains = [p for p in procs if "/SimServer" not in (p.get("CommandLine") or "")]
    if mains:
        print("提醒：有 %d 个 Multisim 窗口开着（用户自己的，不要关）。用户正开着要覆盖的文件时，请对方先不保存关掉"
              % len(mains))
    if orphans and kill:
        for p in orphans:
            subprocess.run(["taskkill", "/F", "/PID", str(p["ProcessId"])], capture_output=True)
        report(True, "已关掉 %d 个残留的仿真服务进程" % len(orphans))
    else:
        report(not orphans, "没有残留的仿真服务进程" if not orphans else
               "有 %d 个残留的仿真服务进程（%s），运行 python doctor.py --kill-orphans 清掉"
               % (len(orphans), " ".join(str(p["ProcessId"]) for p in orphans)), "提醒")
    print("结论：" + ("环境可用" if not fail else "环境不可用，先解决上面的“失败”项"))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main("--kill-orphans" in sys.argv[1:]))
