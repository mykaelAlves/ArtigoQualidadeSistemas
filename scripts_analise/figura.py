import pandas as pd, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
d = pd.read_csv("metricas.csv")
d["msgs_100lloc"] = d[["convention","refactor","warning","error"]].sum(axis=1)/d.lloc*100
T = ["zero-shot","few-shot","chain-of-thought"]; L = ["Zero-shot","Few-shot","CoT"]
P = [("cc_medio","CC média"),("mi","Índice de manut. (MI)"),
     ("pylint_score","Nota Pylint (0–10)"),("msgs_100lloc","Mensagens Pylint/100 linhas")]
fig, ax = plt.subplots(1,4, figsize=(7.2,2.3))
for a,(m,t) in zip(ax,P):
    a.boxplot([d[d.tecnica==x][m] for x in T], tick_labels=L, widths=.55, showfliers=False, medianprops=dict(color="black"))
    for i,x in enumerate(T,1):
        s = d[d.tecnica==x][m]; a.scatter([i+((j%3)-1)*.08 for j in range(len(s))], s, s=7, color="gray", zorder=3)
    a.set_title(t, fontsize=6.5); a.tick_params(labelsize=6); a.grid(axis="y", lw=.3)
plt.setp([l for a in ax for l in a.get_xticklabels()], rotation=30)
plt.tight_layout(); plt.savefig("fig_metricas.pdf"); plt.savefig("fig_metricas.png", dpi=200)
