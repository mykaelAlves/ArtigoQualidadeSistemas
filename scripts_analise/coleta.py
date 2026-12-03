import sys, re, json, subprocess, csv, pathlib
from radon.complexity import cc_visit
from radon.metrics import mi_visit
from radon.raw import analyze
root = pathlib.Path(sys.argv[1]); out = sys.argv[2]
rows = []
for p in sorted(root.glob("*/*/*.py")):
    tarefa, tecnica = p.parts[-3], p.parts[-2]
    rep = int(re.search(r"exec(\d)", p.name).group(1))
    src = p.read_text(encoding="utf-8")
    blocks = cc_visit(src)
    ccs = [b.complexity for b in blocks]
    raw = analyze(src)
    r = subprocess.run([sys.executable, "-m", "pylint", str(p), "--output-format=json2"],
                       capture_output=True, text=True)
    d = json.loads(r.stdout)
    cnt = {"convention":0,"refactor":0,"warning":0,"error":0,"fatal":0}
    for m in d["messages"]:
        cnt[m["type"]] += 1
    rows.append(dict(tarefa=tarefa, tecnica=tecnica, repeticao=rep, arquivo=p.name,
        cc_medio=round(sum(ccs)/len(ccs),3), cc_max=max(ccs), n_blocos=len(ccs),
        mi=round(mi_visit(src, multi=True),2), loc=raw.loc, sloc=raw.sloc, lloc=raw.lloc,
        pylint_score=round(d["statistics"]["score"],2),
        convention=cnt["convention"], refactor=cnt["refactor"], warning=cnt["warning"], error=cnt["error"]+cnt["fatal"]))
with open(out,"w",newline="",encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
print(len(rows), "arquivos")
