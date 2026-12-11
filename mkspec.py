"""从已有的 .ms14（例如手工搭的电路）生成 spec 骨架：switches、parts、nets 取自 Multisim 导出的网表和元件属性。

用法：python mkspec.py 电路.ms14 输出.json

生成的 spec 没有 truth 和 test：期望输出必须按题意另外写进去，不能照着这份接线反推。
元件角色按库自动判断：PROBE 系列为 probe，DCD_HEX 为 display，七段数码管为 seg7，时钟电压源为 clock，
带 XSPICE 门模型（d_and、d_nand……）的为 gate，其他数字芯片为 chip，发光二极管为 led，其余（电阻、电容、晶体管、
555 等）为 part；电阻电容的取值没有导出，需要时按电路补 value。开关是 S1～Sn 连续编号时 switches 写个数，
否则写成按名字排序的列表，truth 里的 S1、S2… 依次指列表里的开关。
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msrun  # noqa: E402
import netcheck  # noqa: E402
import simtest  # noqa: E402
import speccheck  # noqa: E402

GATE_MODELS = ("d_and", "d_nand", "d_or", "d_nor", "d_xor", "d_xnor", "d_inverter", "d_buffer")


def role(c):
    lb = c["lib"]
    if lb[:2] == ["Indicators", "PROBE"]:
        return "probe"
    if lb[2] == "DCD_HEX":
        return "display"
    if lb[2].startswith("SEVEN_SEG_COM_"):
        return "seg7"
    if lb[2] == "CLOCK_VOLTAGE":
        return "clock"
    if c["tmpl"].startswith("a") and c["mtext"][:6].upper() == ".MODEL":
        gate = c["mtext"].split()[2] in GATE_MODELS or speccheck._model(c["lib"]) in speccheck.SECTIONS
        return "gate" if gate else "chip"
    if lb[:2] == ["Diodes", "LED"]:
        return "led"
    return "part"


def main(ms14_path, out_path):
    local = msrun.ascii_copy(os.path.abspath(ms14_path))
    nets = netcheck.netlist(local)
    comps = simtest.components(local)
    wired = {r.split(".")[0] for ns in nets.values() for r in ns}
    sw = sorted((c["ref"] for c in comps if c["lib"][2] == "SPDT"), key=lambda s: (len(s), s))
    parts, seen = [], set()
    for c in comps:
        if c["ref"] in seen or c["ref"] in sw or c["type"] in ("VCC", "GROUND"):
            continue
        seen.add(c["ref"])
        r = role(c)
        if r in ("part", "led") and c["ref"] not in wired:     # 仪表等没接线的东西不进 parts
            continue
        parts.append({"name": c["ref"], "role": r, "lib": c["lib"]})
    order = {"chip": 0, "gate": 1, "clock": 2, "part": 3, "led": 4, "probe": 5, "display": 6, "seg7": 7}
    parts.sort(key=lambda p: (order[p["role"]], len(p["name"]), p["name"]))
    digital = {p["name"] for p in parts if p["role"] in ("chip", "gate")}
    spec_nets = {}
    for n, refs in sorted(nets.items(), key=lambda kv: (len(kv[0]), kv[0])):
        # 数字芯片的电源脚是隐藏的、自动接入，不写；555 这类电源脚画在符号上的要照样连线，保留
        keep = sorted(r for r in refs if not (re.match(r"U\d+\.(VCC|GND)$", r) and r.split(".")[0] in digital))
        if len(keep) >= 2:
            spec_nets["N" + re.sub(r"\W", "_", n)] = keep
    numbered = sw == ["S%d" % i for i in range(1, len(sw) + 1)]
    spec = {"switches": len(sw) if numbered else sw, "parts": parts, "nets": spec_nets}
    text = json.dumps(spec, ensure_ascii=False, indent=2)
    text = re.sub(r'\[\s+([^\[\]{}]*?)\s+\]', lambda m: "[" + re.sub(r",\s+", ", ", m.group(1)) + "]", text)
    open(out_path, "w", encoding="utf-8").write(text + "\n")
    print("结论：成功。已写出 %s（%d 个开关、%d 个元件、%d 个网络），truth 或 test 需按题意补上"
          % (out_path, len(sw), len(parts), len(spec_nets)))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1], sys.argv[2]))
