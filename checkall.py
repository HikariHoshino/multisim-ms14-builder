"""对 specs 里的每份 spec 依次跑三道关卡（speccheck、netcheck、simtest），最后汇总。

spec 文件名 实验X_题名.json 对应电路文件 项目根目录\\实验X_Multisim\\题名.ms14，样例_题名.json 对应本目录
samples\\题名.ms14；找不到电路文件的 spec 跳过并列出。
会调 Multisim，一次只跑一个电路；三道关卡在本进程里运行、共用同一组 Multisim 会话，整批只启动一次 Multisim。

用法：python checkall.py [文件名里要包含的文字 …]     不给参数就跑全部
"""
import contextlib
import glob
import io
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import netcheck  # noqa: E402
import simtest  # noqa: E402
import speccheck  # noqa: E402


def last(fn, *args):
    """在本进程里运行一道关卡，截下它的输出。三道关卡共用同一组 Multisim 会话，整批只启动一次 Multisim。"""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            fn(*args)
    except Exception:
        buf.write(traceback.format_exc() + "结论：失败。工具内部错误\n")
    text = buf.getvalue()
    lines = text.strip().splitlines()
    concl = next((l for l in reversed(lines) if l.startswith("结论：")), "结论：没有输出结论行")
    info = next((l for l in lines if l.startswith("仿真点数")), "")
    return concl, info, text


def main(keys):
    specs = sorted(glob.glob(os.path.join(HERE, "specs", "*.json")))
    specs = [s for s in specs if all(k in os.path.basename(s) for k in keys)]
    rows, skipped, t0 = [], [], time.time()
    ok_words = ("结论：spec 通过", "结论：网表与 spec 一致", "结论：仿真结果与测试表全部一致")
    for i, s in enumerate(specs, 1):
        m = re.match(r"(实验.+?|样例)_(.+)\.json$", os.path.basename(s))
        if m and m.group(1) == "样例":         # 工具自带的样例电路（模拟元件等），放在本目录 samples 下
            ms = os.path.join(HERE, "samples", m.group(2) + ".ms14")
        else:
            ms = os.path.join(ROOT, m.group(1) + "_Multisim", m.group(2) + ".ms14") if m else ""
        if not ms or not os.path.exists(ms):
            skipped.append((os.path.basename(s), "找不到对应的电路文件"))
            continue
        if "nets" not in json.load(open(s, encoding="utf-8")):
            skipped.append((os.path.basename(s), "spec 没写 nets，只放元件，无从核对"))
            continue
        print("[%d/%d] %s（已用 %.0f 秒）" % (i, len(specs), os.path.basename(ms), time.time() - t0), flush=True)
        res = []
        for fn, args in ((speccheck.main, (s,)), (netcheck.main, (ms, s)), (simtest.main, (ms, s))):
            concl, info, full = last(fn, *args)
            res.append(concl)
            print("    " + concl + ("（%s）" % info if info else ""), flush=True)
            if not concl.startswith(ok_words):
                print("\n".join("      " + l for l in full.strip().splitlines()[-15:]), flush=True)
        rows.append((os.path.basename(ms), all(c.startswith(ok_words) for c in res)))
    print("\n汇总（用时 %.0f 秒）：" % (time.time() - t0))
    for name, ok in rows:
        print("  %s  %s" % ("通过" if ok else "失败", name))
    for s, why in skipped:
        print("  跳过  %s（%s）" % (s, why))
    bad = sum(1 for _, ok in rows if not ok)
    print("结论：" + ("%d 个电路三道关卡全部通过" % len(rows) if not bad and rows else "%d 个电路未通过" % bad if bad
                      else "没有可测的电路"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:])
