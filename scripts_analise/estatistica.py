import sys, json, itertools, numpy as np, pandas as pd
from scipy.stats import friedmanchisquare, wilcoxon
d = pd.read_csv(sys.argv[1])
d["pylint_total"] = d[["convention","refactor","warning","error"]].sum(axis=1)
d["msgs_100lloc"] = d.pylint_total / d.lloc * 100
d["conv_100lloc"] = d.convention / d.lloc * 100
d["ref_100lloc"] = d.refactor / d.lloc * 100
T = ["zero-shot","few-shot","chain-of-thought"]
mets = ["cc_medio","cc_max","mi","loc","pylint_score","pylint_total","msgs_100lloc","convention","conv_100lloc","refactor","ref_100lloc","warning"]
med = d.groupby(["tarefa","tecnica"])[mets].median().reset_index()
res = {}
for m in mets:
    w = med.pivot(index="tarefa", columns="tecnica", values=m)[T]
    chi, p = friedmanchisquare(*[w[t] for t in T])
    W = chi / (len(w)*(len(T)-1))
    pares = {}
    for a,b in itertools.combinations(T,2):
        diff = w[a]-w[b]
        pares[f"{a} vs {b}"] = dict(p=None if (diff==0).all() else float(wilcoxon(w[a],w[b]).pvalue),
                                    menor_em=f"{(diff<0).sum()}/5 tarefas para {a}; {(diff>0).sum()}/5 para {b}")
    res[m] = dict(mediana={t: round(float(w[t].median()),2) for t in T},
                  minmax={t: [round(float(w[t].min()),2), round(float(w[t].max()),2)] for t in T},
                  friedman_chi2=round(float(chi),3), p=round(float(p),4), kendall_W=round(float(W),3), pares=pares)
json.dump(res, open("resultados.json","w"), indent=1, ensure_ascii=False)
for m,r in res.items():
    print(f"{m:14s} med={r['mediana']} chi2={r['friedman_chi2']} p={r['p']} W={r['kendall_W']}")
print()
for m in ["mi","pylint_score","msgs_100lloc","loc"]:
    print(m); w = med.pivot(index="tarefa", columns="tecnica", values=m)[T].round(2); print(w.to_string())
