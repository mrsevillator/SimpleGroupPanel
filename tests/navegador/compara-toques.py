# Uso: python compara-toques.py <carpeta> <prefijo>. Compara <prefijo>-A-0.json (normal) con <prefijo>-A-1.json (VIEJO=1); también B y C.
import json, sys, difflib, pathlib
sys.stdout.reconfigure(encoding="utf-8")
S = pathlib.Path(sys.argv[1]); pre = sys.argv[2]; out = []
total = cov = 0
for g in "ABC":
    a, b = (S / f"{pre}-{g}-0.json", S / f"{pre}-{g}-1.json")
    if not a.exists() or not b.exists(): continue
    a, b = (json.loads(x.read_text(encoding="utf-8")) for x in (a, b))
    for k in sorted(set(a) | set(b)):
        total += 1
        if k not in a or k not in b: print("SOLO EN", "normal" if k in a else "iPhone", "·", k[:200]); out.append(k); continue
        x, y = a[k], b[k]
        if x == "tapado" and y == "tapado": cov += 1
        if x == y: continue
        if isinstance(x, str) or isinstance(y, str): print("DISTINTO", k[:200], "·", str(x)[:40], "/", str(y)[:40]); out.append(k); continue
        diff = [f for f in x if x[f] != y[f]]
        print("DISTINTO", k[:230], "·", ", ".join(diff))
        for f in diff:
            if f == "texto":
                s = difflib.SequenceMatcher(None, x[f], y[f], autojunk=False)
                for op, i1, i2, j1, j2 in [o for o in s.get_opcodes() if o[0] != "equal"][:3]: print("      texto normal «" + x[f][i1:i2][:90] + "» / iPhone «" + y[f][j1:j2][:90] + "»")
            else: print(f"      {f}: normal «{x[f][:140]}» / iPhone «{y[f][:140]}»")
        out.append(k)
print(total, "toques comparados;", len(out), "distintos;", cov, "tapados en los dos")
json.dump(out, open(S / f"{pre}-distintos.json", "w", encoding="utf-8"), ensure_ascii=False)
