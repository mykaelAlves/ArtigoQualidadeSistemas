import sys, glob, json, subprocess, collections, re, pathlib
root = pathlib.Path(sys.argv[1]); c = collections.defaultdict(collections.Counter)
for p in sorted(root.glob("*/*/*.py")):
    r = subprocess.run([sys.executable,"-m","pylint",str(p),"--output-format=json2"],capture_output=True,text=True)
    for m in json.loads(r.stdout)["messages"]:
        c[p.parts[-2]][f'{m["messageId"]} {m["symbol"]}'] += 1
for t,cc in c.items():
    print("==",t, sum(cc.values())); [print("  ",k,v) for k,v in cc.most_common(8)]
