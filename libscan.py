"""全库扫描：每个系列抽几个型号交给 Multisim 接口 ReplaceComponent 放置，记录哪些能放、哪些让接口崩溃。

结果逐条追加到 libscan.jsonl（每行 {"lib": [组, 系列, 型号], "ok": true/false}），重跑时跳过已测过的型号，断电后可接着跑。
一批放多个型号；接口在第 k 个崩溃时，前面的记为能放、第 k 个记为崩溃，剩下的进下一批。不改 api_bad.json。

用法：python libscan.py [每系列抽样数，默认 3] [每批型号数，默认 30]
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import ms14  # noqa: E402
import msedit  # noqa: E402

OUT = os.path.join(HERE, "libscan.jsonl")


def samples(per):
    """每个系列按型号名排序后均匀抽 per 个。"""
    ser = {}
    for line in open(os.path.join(HERE, "lib_catalog.tsv"), encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        if len(f) >= 3 and f[2]:
            ser.setdefault((f[0], f[1]), []).append(f[2])
    out = []
    for (g, s), models in sorted(ser.items()):
        models = sorted(set(models))
        idx = sorted({round(i * (len(models) - 1) / max(per - 1, 1)) for i in range(per)}) if len(models) > 1 else [0]
        out += [[g, s, models[i]] for i in idx]
    return out


def probe_circuit(libs):
    """底板上放 len(libs) 个扶正的开关占位 P1、P2……，等着交给 build.replace_parts。"""
    c = msedit.Circuit(ms14.decode(open(os.path.join(HERE, "base.ms14"), "rb").read()))
    for n in [n for n in c.components() if n.startswith("U")]:
        c.delete(n)
    for i in range(len(libs)):
        ph = "P%d" % (i + 1)
        c.clone("S1", ph)
        c.rotate180(ph)
        c.graphic_of(c.components()[ph])[0].attrib["OrientationFlip"] = "0"
    return c


def probe(libs):
    """把 libs 依次放进一个电路。返回 (能放的个数, 是否崩溃)：崩溃时第 n 个就是崩溃的那个。"""
    c = probe_circuit(libs)
    try:
        build.replace_parts(c, [{"lib": lib} for lib in libs], set())
        return len(libs), False
    except build.ApiCrash as e:
        return (e.k if e.k is not None else len(libs)), e.k is not None


def main(per=3, batch=30):
    done = set()
    if os.path.exists(OUT):
        for line in open(OUT, encoding="utf-8"):
            done.add("|".join(json.loads(line)["lib"]))
    todo = [lib for lib in samples(per) if "|".join(lib) not in done]
    known = build.api_bad()                  # 已知整系列放不了的不再让接口崩一次，直接记为崩溃
    with open(OUT, "a", encoding="utf-8") as f:
        for lib in [lib for lib in todo if build.needs_donor(lib, known)]:
            f.write(json.dumps({"lib": lib, "ok": False, "known": True}, ensure_ascii=False) + "\n")
            done.add("|".join(lib))
    todo = [lib for lib in todo if not build.needs_donor(lib, known)]
    total, t0, n0 = len(todo) + len(done), time.time(), len(done)
    print("待测 %d 个型号（已测 %d）" % (len(todo), len(done)), flush=True)
    import contextlib
    import io
    while todo:
        chunk = todo[:batch]
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                n, crashed = probe(chunk)
            except SystemExit as e:          # 型号在库里找不到等：整批逐个重测
                n, crashed = 0, True
                if len(chunk) > 1:
                    batch = 1
                    continue
        with open(OUT, "a", encoding="utf-8") as f:
            for lib in chunk[:n]:
                f.write(json.dumps({"lib": lib, "ok": True}, ensure_ascii=False) + "\n")
            if crashed:
                f.write(json.dumps({"lib": chunk[n], "ok": False}, ensure_ascii=False) + "\n")
                print("崩溃：%s" % " / ".join(chunk[n]), flush=True)
        todo = todo[n + (1 if crashed else 0):]
        batch = max(batch, 30)
        k = total - len(todo)
        rate = (k - n0) / (time.time() - t0)
        print("进度 %d/%d，%.2f 个/秒，预计还要 %.0f 秒" % (k, total, rate, len(todo) / rate if rate else 0), flush=True)
    bad = {}
    for line in open(OUT, encoding="utf-8"):
        r = json.loads(line)
        bad.setdefault("|".join(r["lib"][:2]), []).append(r["ok"])
    crash = sorted(k for k, v in bad.items() if not any(v))
    part = sorted(k for k, v in bad.items() if any(v) and not all(v))
    print("整个系列放不了：%d 个；部分型号放不了：%d 个：%s" % (len(crash), len(part), part))
    print("结论：成功。扫描完成，结果在 libscan.jsonl")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(*[int(a) for a in sys.argv[1:3]])
