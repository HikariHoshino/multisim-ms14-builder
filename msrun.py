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
import threading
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


PARALLEL = False                             # 置为 True 时 run_ps 改用 run_ps_owned，允许多个线程同时调 Multisim
_START = threading.Lock()


def _kill_owned(mains):
    """关掉 mains 这几个 Multisim 主进程，以及它们启动的仿真服务进程（命令行里的管道名带着主进程号的十六进制）。"""
    if not mains:
        return
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process -Filter \"Name='multisim.exe'\" | "
                          "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"],
                         capture_output=True, text=True, errors="replace").stdout
    tags = ["\\multisim\\%x\\" % m for m in mains]
    pids = set(mains)
    for line in out.splitlines():
        f = line.split("\t", 1)
        if len(f) == 2 and f[0].strip().isdigit() and any(t in f[1].lower() for t in tags):
            pids.add(int(f[0]))
    for pid in pids & multisim_pids():
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)


def run_ps_owned(script, *args, timeout=300):
    """同 run_ps，但只清理本次自己启动的 Multisim：启动时加锁，脚本连上接口后写出就绪文件，此刻新出现的主进程归本次所有；
    结束（含崩溃、超时）后只关它和它的仿真服务进程。脚本须支持第 4 个参数（就绪文件），如 msapi.ps1。"""
    ready = os.path.join(ascii_dir(), "ready.txt")
    with _START:
        before = multisim_pids()
        p = subprocess.Popen([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, script), *args, ready],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        t0 = time.time()
        while not os.path.exists(ready) and p.poll() is None and time.time() - t0 < 120:
            time.sleep(0.2)
        mine = multisim_pids() - before
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    finally:
        for _ in range(2):                   # 仿真服务进程会晚一两秒才出现，查两轮
            _kill_owned(mine)
            time.sleep(2)
    return subprocess.CompletedProcess(p.args, p.returncode, out, err)


def run_ps(script, *args, timeout=300):
    """用 32 位 PowerShell 运行本目录下的脚本，返回 CompletedProcess；结束后清理本次新增的 Multisim 进程。"""
    if PARALLEL:
        return run_ps_owned(script, *args, timeout=timeout)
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


class Session:
    """常驻的 Multisim 会话（msserver.ps1）：启动一次，之后逐条发命令。一次检查多个电路时省掉每次十几秒的启动。
    结束时（close 或进程退出）只关掉本会话自己启动的 multisim.exe（每条命令结束时记下新出现、又不属于
    其他会话的进程）；会话崩溃退出后，下次取会话时先清掉它留下的进程再重启。"""

    def __init__(self):
        import queue
        import threading
        self.before = multisim_pids()
        self.p = subprocess.Popen([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   os.path.join(HERE, "msserver.ps1")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  encoding="utf-8", errors="replace")
        self.q = queue.Queue()
        self.dead, self.mine = False, set()
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout] + [self.q.put(None)],
                         daemon=True).start()
        self._read(120)

    def _claim(self):
        others = set().union(*[s.mine for s in _sessions.values() if s is not self])
        self.mine |= multisim_pids() - self.before - others

    def _read(self, timeout):
        import queue
        out, deadline = [], time.time() + timeout
        while True:
            try:
                line = self.q.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                raise RuntimeError("Multisim 会话 %d 秒没有响应：%s" % (timeout, "".join(out)[-1000:]))
            if line is None:
                self.dead = True
                raise RuntimeError("Multisim 会话意外退出：" + "".join(out)[-2000:])
            if line.rstrip("\n") in ("@@END", "@@READY"):
                self._claim()
                text = "".join(out)
                if "@@ERR" in text:
                    raise RuntimeError(text[text.index("@@ERR") + 6:].strip())
                return text
            out.append(line)

    def call(self, *args, timeout=600):
        try:
            self.p.stdin.write("\t".join(args) + "\n")
            self.p.stdin.flush()
        except OSError:
            self.dead = True
            raise RuntimeError("Multisim 会话已经退出")
        return self._read(timeout)

    def close(self):
        try:
            self.p.stdin.write("quit\n")
            self.p.stdin.flush()
            self.p.wait(15)
        except Exception:
            pass
        self._claim()
        for _ in range(2):
            for pid in self.mine & multisim_pids():
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            time.sleep(2)


_sessions = {}


def session(kind="main"):
    """本进程共用的 Multisim 会话，第一次调用时启动，进程退出时自动关闭。
    kind="sim" 是专门跑命令行仿真的另一个会话：在同一个 Multisim 里先对电路跑过原生仿真，之后的命令行
    瞬态仿真会卡死不返回，所以导网表（netlist、deck）和跑仿真（sim）分在两个会话里。"""
    s = _sessions.get(kind)
    if s is None or s.dead or s.p.poll() is not None:
        if s is not None:
            s.close()
        import atexit
        s = _sessions[kind] = Session()
        atexit.register(s.close)
    return s


def call(kind, *args, timeout=600):
    """在 kind 会话里执行一条命令；会话中途崩溃退出时换一个新会话重做一次。
    上一个进程刚关掉的 Multisim 还没退干净时，新连上的接口偶尔会访问越界崩溃，重做即可。"""
    try:
        return session(kind).call(*args, timeout=timeout)
    except RuntimeError:
        if not session_dead(kind):
            raise
        return session(kind).call(*args, timeout=timeout)


def session_dead(kind):
    s = _sessions.get(kind)
    return s is not None and (s.dead or s.p.poll() is not None)
