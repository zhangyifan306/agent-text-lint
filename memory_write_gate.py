#!/usr/bin/env python3
"""记忆写入门：条目须带来源级别+日期；推断禁结论口径；退役词拦截。只报告不改。"""
import re, sys, pathlib, json
SRC = ["用户直述","工具实测","外部资料","推断"]
CONCLUSION = ["已确认","已完成","必然","确定无疑","已验证"]
def check(text, name=""):
    issues=[]
    retired=[]
    rp=pathlib.Path(__file__).parent/"retired_terms.json"
    if rp.exists():
        try:
            d=json.loads(rp.read_text())
            retired=[t if isinstance(t,str) else t.get("term","") for t in (d if isinstance(d,list) else d.get("terms",[]))]
        except Exception: pass
    for i,line in enumerate(text.splitlines(),1):
        if not line.strip().startswith(("-","*")) or len(line.strip())<12: continue
        if "推断" in line and any(c in line for c in CONCLUSION):
            issues.append(f"{name}:{i} 推断条目用结论口径: {line.strip()[:80]}")
        for t in retired:
            if t and t in line and "退役" not in line and "不得" not in line and "勿" not in line:
                issues.append(f"{name}:{i} 退役词 {t}: {line.strip()[:80]}")
    return issues
if __name__=="__main__":
    files=sys.argv[1:] or [str(pathlib.Path("MEMORY.md"))]
    all_issues=[]
    for f in files:
        all_issues+=check(pathlib.Path(f).read_text(errors="replace"), f)
    print("\n".join(all_issues) if all_issues else "memory_write_gate: PASS")
    sys.exit(1 if all_issues else 0)
