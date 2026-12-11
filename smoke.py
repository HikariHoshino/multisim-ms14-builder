"""批量冒烟验证：对接口放不了、只能移植或同符号派生的型号，各生成一个最小电路跑完 build、netcheck、simtest 三步。

最小电路：被测元件第 1 脚经电阻 R2 接开关输出，其余引脚接地；开关 S1 另经电阻 R1 接地，测 R1 上的电压。被测元件的模型只要进不了仿真（派生出错、
模型文本坏掉），整个仿真就失败。只证明“能放、能连、模型能进仿真”，元件功能另由各题的 truth / test 核对。
只测单单元元件；电源类（组 Sources）跳过，它们接地即短路；库里没有仿真模型的型号跳过。

每个“符号 + 各脚叫法”组抽一个型号，组内优先选不是样本本身的型号（走派生）。结果逐条追加到 smoke.jsonl，重跑跳过已测的。
会调 Multisim，不要和其他调 Multisim 的命令同时运行。

用法：python smoke.py [最多测几个，默认 150]
"""
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import mslib  # noqa: E402

OUT = os.path.join(HERE, "smoke.jsonl")
WORK = os.path.join(HERE, "smoke_out")


def no_model():
    """库里仿真模型为空的型号（FPGA、单片机等只能画图、不能仿真），不参加冒烟验证。"""
    rows = mslib.query("select g.Family_Group, f.Family_Name, c.Component_Name, iif(md.DATA is null, 0, len(md.DATA))" +
                       mslib._FROM + " left join (SYS_MAPPING_COMP_MODEL mm left join SYS_MODEL md on md.MODEL_ID = mm.Model_ID)"
                       " on mm.Component_ID = c.Component_ID")
    size = {}
    for g, f, n, l in rows:
        k = "|".join((g, f, n.strip()))
        size[k] = size.get(k, 0) + int(l or 0)
    return {k for k, v in size.items() if v == 0}


def candidates():
    bad = build.api_bad()
    syms, donors, empty = mslib.symbols(), mslib.donors(), no_model()
    have = {syms[k] for k in donors if k in syms}
    groups = {}
    for g, f, n, _, sec, _ in mslib.catalog():
        key = "|".join((g, f, n))
        s = syms.get(key, "")
        # 单单元元件的引脚名取符号上的叫法（封装引脚名如 D1、D2 在电路里不存在）；带点号的引脚名写不进 spec
        pins = s.split(":", 1)[1].split() if s.count(":") == 1 and "," not in s else []
        if g == "Sources" or not pins or key in empty or any("." in p for p in pins) or not build.needs_donor([g, f, n], bad):
            continue
        if s in have:
            groups.setdefault(s, []).append(([g, f, n], pins, key in donors))
    out = []
    rnd = random.Random(1)
    for k in sorted(groups):
        c = groups[k]
        derived = [x for x in c if not x[2]]
        out.append(rnd.choice(derived or c))
    rnd.shuffle(out)
    return out


def spec_for(lib, pins):
    """被测元件第 1 脚经 R2 接开关输出，其余脚接地。所有脚都接地会让电感这类两端元件成为零电压回路，仿真解不出来。"""
    return {"switches": 1,
            "parts": [{"name": "R1", "role": "part", "lib": ["Basic", "RESISTOR", "RESISTOR_VIRTUAL"], "value": "1k"},
                      {"name": "R2", "role": "part", "lib": ["Basic", "RESISTOR", "RESISTOR_VIRTUAL"], "value": "1k"},
                      {"name": "X1", "role": "part", "lib": lib}],
            "nets": {"NVCC": ["VCC.VCC", "S1.3"], "N0": ["0.1", "S1.1", "R1.2"] + ["X1." + p for p in pins[1:]],
                     "NIN": ["S1.2", "R1.1", "R2.1"], "NX": ["R2.2", "X1." + pins[0]]},
            "step": "100us",
            "test": [{"set": {"S1": 1}, "expect": {"V(R1.1)": 5}}, {"set": {"S1": 0}, "expect": {"V(R1.1)": [-0.01, 0.01]}}]}


def last(text):
    return next((l for l in reversed(text.strip().splitlines()) if l.startswith("结论：")), "结论：没有输出结论行")


def main(limit=150):
    os.makedirs(WORK, exist_ok=True)
    done = set()
    if os.path.exists(OUT):
        done = {"|".join(json.loads(l)["lib"]) for l in open(OUT, encoding="utf-8")}
    todo = [c for c in candidates() if "|".join(c[0]) not in done][:max(0, limit - len(done))]
    print("待测 %d 个（已测 %d）" % (len(todo), len(done)), flush=True)
    t0 = time.time()
    for i, (lib, pins, is_donor) in enumerate(todo, 1):
        name = "smoke_%04d" % (len(done) + i)
        sp, ms = os.path.join(WORK, name + ".json"), os.path.join(WORK, name + ".ms14")
        json.dump(spec_for(lib, pins), open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        res = {"lib": lib, "how": "移植" if is_donor else "派生", "file": name}
        for step, cmd in (("build", ["build.py", sp, ms, "--force"]), ("netcheck", ["netcheck.py", ms, sp]),
                          ("simtest", ["simtest.py", ms, sp])):
            r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, cmd[0])] + cmd[1:], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", cwd=HERE, timeout=900)
            res[step] = last(r.stdout + r.stderr)
            ok = res[step].startswith(("结论：成功", "结论：网表与 spec 一致", "结论：仿真结果与测试表全部一致"))
            if not ok:
                res["detail"] = (r.stdout + r.stderr).strip().splitlines()[-12:]
                break
        res["ok"] = ok
        open(OUT, "a", encoding="utf-8").write(json.dumps(res, ensure_ascii=False) + "\n")
        el = time.time() - t0
        print("[%d/%d] %s %s %s（%.0f 秒，预计还要 %.0f 秒）" % (i, len(todo), "通过" if ok else "失败", res["how"],
              " / ".join(lib), el, el / i * (len(todo) - i)), flush=True)
    rows = [json.loads(l) for l in open(OUT, encoding="utf-8")]
    bad = [r for r in rows if not r["ok"]]
    print("通过 %d，失败 %d" % (len(rows) - len(bad), len(bad)))
    print("结论：" + ("%d 个型号三步全部通过" % len(rows) if not bad else "%d 个型号未通过，见 smoke.jsonl" % len(bad)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(*[int(a) for a in sys.argv[1:2]])
