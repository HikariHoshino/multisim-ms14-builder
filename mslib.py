"""Multisim 元件库目录：从库文件 MSCOMP_S.PRD 导出全部元件的 组 / 系列 / 型号 / 引脚 / 说明，供 spec 的 lib 查询。

用法：python mslib.py 关键字 [关键字 …]     列出组、系列、型号或说明里同时含全部关键字的元件（不分大小写）
      python mslib.py --refresh            重新导出目录（Multisim 升级或装了新元件后）

目录第一次使用时自动导出到本目录的 lib_catalog.tsv，之后直接读这个文件，查询不需要 Multisim。
库文件是带口令的 Jet 数据库，口令按 Jet 4 的规则从文件头解出；只读打开，不改库。
"""
import os
import re
import shutil
import struct
import subprocess
import sys

import msrun

HERE = os.path.dirname(os.path.abspath(__file__))
DB = r"C:\ProgramData\National Instruments\Circuit Design Suite\14.3\database\MSCOMP_S.PRD"
CATALOG = os.path.join(HERE, "lib_catalog.tsv")
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
_KEY = [0x6aba, 0x37ec, 0xd561, 0xfa9c, 0xcffa, 0xe628, 0x272f, 0x608a, 0x0568, 0x367b,
        0xe3c9, 0xb1df, 0x654b, 0x4313, 0x3ef3, 0x33b1, 0xf008, 0x5b79, 0x24ae, 0x2a7c]


def password(path=DB):
    """Jet 4 文件头 0x42 处 20 个字与固定密钥异或，偶数位再与 0x66 处的字异或。"""
    head = open(path, "rb").read(0x80)
    w = struct.unpack("<20H", head[0x42:0x42 + 40])
    magic = struct.unpack("<H", head[0x66:0x68])[0] ^ _KEY[18]
    out = ""
    for i in range(18):
        c = w[i] ^ _KEY[i] ^ (magic if i % 2 == 0 else 0)
        if c:
            out += chr(c)
    return out


_PS = r'''
$cs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source='" + $args[0] + "';Jet OLEDB:Database Password=" + $args[1] + ";Mode=Read"
$cn = New-Object System.Data.OleDb.OleDbConnection $cs
$cn.Open()
$cmd = $cn.CreateCommand()
$cmd.CommandText = "select g.Family_Group, f.Family_Name, c.Component_Name, c.Pinout, c.Sec_Number, c.Function from (SYS_COMPONENT c inner join SYS_CONFIGURATION f on c.Family_ID = f.Family_ID) inner join SYS_CONFIGURATION_GROUPS g on f.Family_Group_ID = g.Family_Group_ID"
$r = $cmd.ExecuteReader()
$w = New-Object System.IO.StreamWriter($args[2], $false, (New-Object System.Text.UTF8Encoding $false))
while ($r.Read()) {
  $f = 0..5 | ForEach-Object { ("" + $r.GetValue($_)) -replace "[\t\r]", " " -replace "\n", " " }
  $w.WriteLine(($f -join "`t"))
}
$w.Close(); $r.Close(); $cn.Close()
'''


def refresh():
    # Jet 驱动在含中文的当前目录下打不开库（报“Not a valid file name”），脚本、输出、工作目录都放英文临时目录
    work = msrun.ascii_dir()
    ps, tmp = os.path.join(work, "mslib.ps1"), os.path.join(work, "catalog.tsv")
    open(ps, "w", encoding="utf-8-sig").write(_PS)
    r = subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, DB, password(), tmp],
                       capture_output=True, text=True, errors="replace", cwd=work)
    if not os.path.exists(tmp) or r.stderr.strip() or os.path.getsize(tmp) == 0:
        raise RuntimeError("导出元件库目录失败：" + r.stdout + r.stderr)
    shutil.copyfile(tmp, CATALOG)


def catalog():
    """[(组, 系列, 型号, 引脚列表, 单元数, 说明)]，同一型号可能出现在多个系列里。"""
    if not os.path.exists(CATALOG):
        refresh()
    rows = []
    for line in open(CATALOG, encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        if len(f) == 6:
            rows.append((f[0], f[1], f[2], f[3].split(), f[4], f[5]))
    return rows


def find(*keys):
    keys = [k.lower() for k in keys]
    return [r for r in catalog() if all(k in " ".join((r[0], r[1], r[2], r[5])).lower() for k in keys)]


def exists(lib):
    """lib = [组, 系列, 型号] 是否在库里。"""
    return any(list(r[:3]) == list(lib) for r in catalog())


_PS_SEC = r'''
$cs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source='" + $args[0] + "';Jet OLEDB:Database Password=" + $args[1] + ";Mode=Read"
$cn = New-Object System.Data.OleDb.OleDbConnection $cs
$cn.Open()
$w = New-Object System.IO.StreamWriter($args[2], $false, (New-Object System.Text.UTF8Encoding $false))
$from = " from ((SYS_COMPONENT c inner join SYS_CONFIGURATION f on c.Family_ID = f.Family_ID) inner join SYS_CONFIGURATION_GROUPS g on f.Family_Group_ID = g.Family_Group_ID)"
$where = " where g.Family_Group = '" + $args[3] + "' and f.Family_Name = '" + $args[4] + "' and c.Component_Name = '" + $args[5] + "'"
$q1 = "select 'SEC', m.Sec_Order, m.Pinout_ANSI" + $from + " inner join SYS_MAPPING_COMP_SYMBOL m on c.Component_ID = m.Component_ID" + $where + " order by m.Sec_Order"
$q2 = "select 'PKG', c.Pinout, p.Pinout" + $from + " inner join SYS_MAPPING_COMP_PACKAGE p on c.Component_ID = p.Component_ID" + $where
foreach ($q in @($q1, $q2)) {
  $cmd = $cn.CreateCommand(); $cmd.CommandText = $q
  $r = $cmd.ExecuteReader()
  while ($r.Read()) { $w.WriteLine(((0..2 | ForEach-Object { (("" + $r.GetValue($_)) -replace "\s+", " ").Trim() }) -join "`t")) }
  $r.Close()
}
$w.Close(); $cn.Close()
'''
SECTIONS = os.path.join(HERE, "sections_cache.json")


def sections(lib):
    """多单元元件（一片里几个门、两个触发器）各单元的引脚：[(单元引脚名列表, 对应的物理引脚号列表)]，按单元顺序。
    取自库里的符号映射表（各单元的引脚名）和封装映射表：元件的 Pinout 列按逻辑顺序列出全部引脚名，
    封装的 Pinout 列逐个给出它们的物理引脚号（74LS74N 这类逻辑顺序和物理顺序不同）。按 lib 缓存在 sections_cache.json。"""
    import json
    key = "|".join(lib)
    try:
        cache = json.load(open(SECTIONS, encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    if key not in cache:
        work = msrun.ascii_dir()
        ps, tmp = os.path.join(work, "sec.ps1"), os.path.join(work, "sec.tsv")
        open(ps, "w", encoding="utf-8-sig").write(_PS_SEC)
        r = subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, DB, password(), tmp] + list(lib),
                           capture_output=True, text=True, errors="replace", cwd=work)
        if not os.path.exists(tmp) or r.stderr.strip():
            raise RuntimeError("查询元件单元失败：" + r.stdout + r.stderr)
        secs, phys = [], {}
        for line in open(tmp, encoding="utf-8"):
            kind, a, b = line.rstrip("\n").split("\t")
            if kind == "SEC":
                secs.append(b.split())
            elif not phys:
                phys = dict(zip(a.split(), b.split()))
        cache[key] = [(pins, [phys.get(q, "") for q in pins]) for pins in secs]
        json.dump(cache, open(SECTIONS, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return [tuple(x) for x in cache[key]]


SAMPLES = r"C:\Users\Public\Documents\National Instruments\Circuit Design Suite 14.3\samples"
DONOR_DIR = os.path.join(HERE, "donors")
DONORS = os.path.join(HERE, "donors_index.json")


def _donor_files():
    import glob
    root = os.path.dirname(os.path.dirname(HERE))
    pats = [os.path.join(SAMPLES, "**", "*.ms14"), os.path.join(DONOR_DIR, "**", "*.ms14"),
            os.path.join(root, "实验*_Multisim", "**", "*.ms14")]
    return sorted({f for p in pats for f in glob.glob(p, recursive=True)})


def donors():
    """样本元件索引 {"组|系列|型号": [文件, 元件内部名]}：Multisim 接口放不了的元件（普通电阻电容电感、
    部分晶体管等），build.py 从这些现成电路里把同型号元件整个移植过来。来源是 Multisim 自带的示例电路、
    项目里各实验的电路，以及本目录 donors 文件夹（放一个手工搭好、含所需元件的电路即可）。
    索引按文件修改时间缓存在 donors_index.json，文件有增减或改动时自动重建。"""
    import json
    files = _donor_files()
    stamp = {f: os.path.getmtime(f) for f in files}
    try:
        cache = json.load(open(DONORS, encoding="utf-8"))
        if cache.get("stamp") == stamp:
            return cache["index"]
    except (OSError, ValueError):
        pass
    import simtest
    index = {}
    for f in files:
        try:
            for c in simtest.components(f):
                index.setdefault("|".join(c["lib"]), [f, c["local"]])
        except Exception:
            continue
    json.dump({"stamp": stamp, "index": index}, open(DONORS, "w", encoding="utf-8"), ensure_ascii=False)
    return index


_PS_QUERY = r'''
$cs = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source='" + $args[0] + "';Jet OLEDB:Database Password=" + $args[1] + ";Mode=Read"
$cn = New-Object System.Data.OleDb.OleDbConnection $cs
$cn.Open()
$w = New-Object System.IO.StreamWriter($args[2], $false, (New-Object System.Text.UTF8Encoding $false))
$cmd = $cn.CreateCommand(); $cmd.CommandText = [IO.File]::ReadAllText($args[3])
$r = $cmd.ExecuteReader()
while ($r.Read()) {
  $f = 0..($r.FieldCount - 1) | ForEach-Object { ("" + $r.GetValue($_)) -replace "\\", "\\" -replace "`t", "\t" -replace "`r", "\r" -replace "`n", "\n" }
  $w.WriteLine(($f -join "`t"))
}
$w.Close(); $r.Close(); $cn.Close()
'''
_FROM = (" from ((SYS_COMPONENT c inner join SYS_CONFIGURATION f on c.Family_ID = f.Family_ID)"
         " inner join SYS_CONFIGURATION_GROUPS g on f.Family_Group_ID = g.Family_Group_ID)")
SYMBOLS = os.path.join(HERE, "lib_symbols.tsv")


def query(sql):
    """在元件库上执行一条 select，返回每行的字段列表（字段里的换行、制表符原样保留）。"""
    work = msrun.ascii_dir()
    ps, sq, tmp = (os.path.join(work, f) for f in ("q.ps1", "q.sql", "q.tsv"))
    open(ps, "w", encoding="utf-8-sig").write(_PS_QUERY)
    open(sq, "w", encoding="utf-8-sig").write(sql)
    if os.path.exists(tmp):
        os.remove(tmp)
    r = subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, DB, password(), tmp, sq],
                       capture_output=True, text=True, errors="replace", cwd=work)
    if not os.path.exists(tmp) or r.stderr.strip():
        raise RuntimeError("查询元件库失败：" + r.stdout + r.stderr)
    unesc = lambda s: re.sub(r"\\([\\trn])", lambda m: {"\\": "\\", "t": "\t", "r": "\r", "n": "\n"}[m.group(1)], s)
    return [[unesc(x) for x in line.rstrip("\n").split("\t")] for line in open(tmp, encoding="utf-8")]


def _q(s):
    return "'" + s.replace("'", "''") + "'"


def symbols():
    """{"组|系列|型号": "符号号:符号各脚的引脚名,…"}：各单元所用符号（ANSI）和符号上每个脚的名字，按单元顺序拼成的键。
    同键的元件画出来完全一样、每个脚叫法也一样，可以互相派生。缓存在 lib_symbols.tsv。"""
    if not os.path.exists(SYMBOLS):
        rows = query("select g.Family_Group, f.Family_Name, c.Component_Name, m.Sec_Order, m.Symbol_ID_ANSI, m.Pinout_ANSI" +
                     _FROM + " inner join SYS_MAPPING_COMP_SYMBOL m on m.Component_ID = c.Component_ID")
        acc = {}
        for g, f, n, o, s, pins in rows:
            acc.setdefault("|".join((g, f, n.strip())), []).append((int(o or 0), s + ":" + " ".join(pins.split())))
        with open(SYMBOLS, "w", encoding="utf-8") as w:
            for k, v in sorted(acc.items()):
                w.write("%s\t%s\n" % (k, ",".join(s for _, s in sorted(v))))
    return dict(line.rstrip("\n").split("\t") for line in open(SYMBOLS, encoding="utf-8"))


NOMODEL = os.path.join(HERE, "lib_nomodel.txt")


def no_model():
    """库里仿真模型为空的型号集合（FPGA、单片机等只能画图、不能仿真），不能当派生样本、也不参加冒烟验证。缓存在 lib_nomodel.txt。"""
    if not os.path.exists(NOMODEL):
        rows = query("select g.Family_Group, f.Family_Name, c.Component_Name, iif(md.DATA is null, 0, len(md.DATA))" + _FROM +
                     " left join (SYS_MAPPING_COMP_MODEL mm left join SYS_MODEL md on md.MODEL_ID = mm.Model_ID)"
                     " on mm.Component_ID = c.Component_ID")
        size = {}
        for g, f, n, l in rows:
            k = "|".join((g, f, n.strip()))
            size[k] = size.get(k, 0) + int(l or 0)
        with open(NOMODEL, "w", encoding="utf-8") as w:
            w.writelines(k + "\n" for k, v in sorted(size.items()) if v == 0)
    return {line.rstrip("\n") for line in open(NOMODEL, encoding="utf-8")}


def model(lib):
    """lib 的引脚顺序和仿真模型：{"pinout": [...], "models": [(单元序号, 模型名, SPICE 模板, 实例参数, 模型文本)],
    "manufacturer": …, "function": …}。"""
    where = " where g.Family_Group = %s and f.Family_Name = %s and c.Component_Name = %s" % tuple(_q(x) for x in lib)
    rows = query("select c.Pinout, c.Manufacturer, c.Function, mm.Sec_Order, mm.Model_ID, mm.Template, mm.Instance_Parameters, "
                 "md.DATA" + _FROM + " inner join (SYS_MAPPING_COMP_MODEL mm left join SYS_MODEL md on md.MODEL_ID = mm.Model_ID)"
                 " on mm.Component_ID = c.Component_ID" + where + " order by mm.Sec_Order")
    if not rows:
        return None
    models = {}                              # 库里偶有同组同系列同名的重复元件，每个单元取第一条
    for r in rows:                           # 库里的文本是 \r\n 换行，Multisim 存进电路文件时只用 \n
        models.setdefault(int(r[3] or 0), (int(r[3] or 0), r[4], r[5], r[6], r[7].replace("\r\n", "\n")))
    return {"pinout": rows[0][0].split(), "manufacturer": rows[0][1], "function": rows[0][2],
            "models": [models[k] for k in sorted(models)]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--refresh"]:
        refresh()
        print("结论：成功。元件库目录共 %d 条" % len(catalog()))
    elif sys.argv[1:]:
        rows = find(*sys.argv[1:])
        for g, f, n, pins, sec, desc in rows[:200]:
            print('["%s", "%s", "%s"]  引脚 %s  %s' % (g, f, n, " ".join(pins), desc))
        print("结论：找到 %d 个%s" % (len(rows), "，只列出前 200 个" if len(rows) > 200 else ""))
    else:
        print(__doc__)
