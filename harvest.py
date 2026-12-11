"""自动收集样本：对还没有样本的每种“符号 + 各脚叫法”（mslib.symbols 的键），用 Multisim 接口放其中一个型号，
放成功的电路存进 donors\\harvest，以后这一组里接口放不了的型号都能由 build.py 从它派生。

多个 Multisim 并行（msrun.PARALLEL，每个只清理自己启动的进程）。每个工作线程一批放多个组各一个型号；
接口在第 k 个崩溃时，前 k 个立即重放一次存下文件，第 k 个所在组换下一个型号、挪到队尾，一组最多试 TRIES 个。
进度逐条记在 harvest.jsonl（{"key": 键, "lib": [...], "ok": true/false}），断电后重跑接着做。
索引重建很慢，donors() 的结果在本次运行里只算一次，新收集的文件不触发重建。

用法：python harvest.py [并行数，默认 4] [每批型号数，默认 30] [每组最多试几个型号，默认 3]
"""
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import libscan  # noqa: E402
import ms14  # noqa: E402
import msrun  # noqa: E402
import mslib  # noqa: E402

LOG = os.path.join(HERE, "harvest.jsonl")
OUT_DIR = os.path.join(mslib.DONOR_DIR, "harvest")
TRIES = 3                                    # 一组最多试几个型号，都崩就留给界面自动化
SERIES_DEAD = 5                              # 一个系列连崩这么多次、一个都没放成，整系列留给界面自动化

_lock = threading.Lock()
_quiet = threading.local()


class _Out:
    """替换 sys.stdout：工作线程放元件时 build 打印的过程信息丢掉，进度行照常输出（redirect_stdout 是全局的，多线程会串）。"""
    def __init__(self, real):
        self.real = real

    def write(self, s):
        return len(s) if getattr(_quiet, "on", False) else self.real.write(s)

    def flush(self):
        self.real.flush()


def place(libs):
    """放 libs，返回 (成功的电路或 None, 崩溃位置或 None)。"""
    _quiet.on = True
    try:
        _, c = build.replace_parts(libscan.probe_circuit(libs), [{"lib": lib} for lib in libs], set())
        return c, None
    except build.ApiCrash as e:
        return None, (e.k if e.k is not None else 0)
    except SystemExit:
        return None, 0
    finally:
        _quiet.on = False


class Harvest:
    def __init__(self):
        os.makedirs(OUT_DIR, exist_ok=True)
        syms = mslib.symbols()
        tried, self.got, self.fails = set(), set(), {}
        if os.path.exists(LOG):
            for line in open(LOG, encoding="utf-8"):
                r = json.loads(line)
                tried.add("|".join(r["lib"]))
                if r["ok"]:
                    self.got.add(r["key"])
                else:
                    self.fails[r["key"]] = self.fails.get(r["key"], 0) + 1
        # 收集来的文件会让 donors() 整体重建索引（几分钟），这里直接用缓存的索引，收集进度另由 harvest.jsonl 补上
        try:
            index = json.load(open(mslib.DONORS, encoding="utf-8"))["index"]
        except (OSError, ValueError):
            index = mslib.donors()
        have = {syms[k] for k in index if k in syms} | self.got
        groups = {}
        for k, v in sorted(syms.items()):
            if v not in have:
                groups.setdefault(v, []).append(k.split("|"))
        self.total = len(groups) + len(self.got)
        whole = {s for s in build.api_bad() if s.count("|") == 1}   # 扫描判定整系列放不了的，不再挨个撞
        self.sok, self.sbad = {}, {}
        if os.path.exists(LOG):
            for line in open(LOG, encoding="utf-8"):
                r = json.loads(line)
                d = self.sok if r["ok"] else self.sbad
                s = "|".join(r["lib"][:2])
                d[s] = d.get(s, 0) + 1
        q = {key: [lib for lib in libs if "|".join(lib) not in tried and "|".join(lib[:2]) not in whole
                   and not self.dead("|".join(lib[:2]))] for key, libs in groups.items()
             if self.fails.get(key, 0) < TRIES}
        q = {k: v for k, v in q.items() if v}
        self.queue = dict(sorted(q.items(), key=lambda kv: self.fails.get(kv[0], 0)))   # 崩过的组排在后面
        self.busy = 0
        self.nfile = len(os.listdir(OUT_DIR))
        self.t0, self.n0 = time.time(), len(self.got)

    def dead(self, series):
        """这个系列已经连崩 SERIES_DEAD 次、一个都没放成：剩下的型号不再试。"""
        return self.sbad.get(series, 0) >= SERIES_DEAD and not self.sok.get(series)

    def take(self, batch):
        with _lock:
            keys = list(self.queue)[:batch]
            items = [(k, self.queue.pop(k)) for k in keys]
            if items:
                self.busy += 1
            return items

    def save(self, c, items):
        with _lock:
            self.nfile += 1
            path = os.path.join(OUT_DIR, "harvest_%04d.ms14" % self.nfile)
        open(path, "wb").write(ms14.encode(c.tobytes()))
        with _lock, open(LOG, "a", encoding="utf-8") as f:
            for k, libs in items:
                f.write(json.dumps({"key": k, "lib": libs[0], "ok": True}, ensure_ascii=False) + "\n")
                self.got.add(k)
                s = "|".join(libs[0][:2])
                self.sok[s] = self.sok.get(s, 0) + 1

    def crashed(self, k, libs):
        with _lock, open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": k, "lib": libs[0], "ok": False}, ensure_ascii=False) + "\n")
            self.fails[k] = self.fails.get(k, 0) + 1
            s = "|".join(libs[0][:2])
            self.sbad[s] = self.sbad.get(s, 0) + 1
            if self.dead(s):                 # 整系列放不了：队列里这个系列的型号全部撤掉
                for kk in list(self.queue):
                    self.queue[kk] = [x for x in self.queue[kk] if "|".join(x[:2]) != s]
                    if not self.queue[kk]:
                        self.queue.pop(kk)
            rest = [x for x in libs[1:] if not self.dead("|".join(x[:2]))]
            if rest and self.fails[k] < TRIES:
                self.queue[k] = rest         # 挪到队尾
            else:
                print("这一组试了 %d 个型号都放不了，留给界面自动化：%s" % (self.fails[k], k), flush=True)

    def put_back(self, items):
        with _lock:
            self.queue = dict(items + list(self.queue.items()))

    def worker(self, batch):
        while True:
            items = self.take(batch)
            if not items:
                with _lock:
                    if self.busy == 0 and not self.queue:
                        return
                time.sleep(1)
                continue
            try:
                c, k = place([libs[0] for _, libs in items])
                if c is not None:
                    self.save(c, items)
                else:
                    self.crashed(*items[k])
                    if k:                    # 崩溃点之前的已知能放，立即重放一次存下文件
                        c2, k2 = place([libs[0] for _, libs in items[:k]])
                        if c2 is not None:
                            self.save(c2, items[:k])
                        else:
                            self.put_back(items[:k])
                    self.put_back(items[k + 1:])
            finally:
                with _lock:
                    self.busy -= 1
                    n = len(self.got) - self.n0
                    rate = n / (time.time() - self.t0)
                    print("已收集 %d/%d，剩 %d 组，%.2f 组/秒，预计还要 %.0f 秒" %
                          (len(self.got), self.total, len(self.queue), rate, len(self.queue) / rate if rate else 0),
                          flush=True)


def main(par=4, batch=30, tries=TRIES):
    global TRIES
    TRIES = tries
    msrun.PARALLEL = True
    sys.stdout = _Out(sys.stdout)
    h = Harvest()
    print("缺样本的组 %d，已收集 %d，待收集 %d，并行 %d" % (h.total, len(h.got), len(h.queue), par), flush=True)
    ts = [threading.Thread(target=h.worker, args=(batch,)) for _ in range(par)]
    for i, t in enumerate(ts):
        t.start()
        time.sleep(3 if i < par - 1 else 0)
    for t in ts:
        t.join()
    left = h.total - len(h.got)
    print("结论：成功。收集完成：%d 组有了样本，%d 组接口放不了、留给界面自动化。样本在 %s" % (len(h.got), left, OUT_DIR))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(*[int(a) for a in sys.argv[1:4]])
