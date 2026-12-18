import os, sys, io
sys.argv=['x']
import importlib.util as u
sp=u.spec_from_file_location('f','fetch_close_spread.py'); f=u.module_from_spec(sp); sp.loader.exec_module(f)
import pandas as pd
df=f.download('20261209', os.environ['FINMIND_TOKEN'])
print('sorted?', (df.sid.values[1:]>=df.sid.values[:-1]).all())
for s in ['1343','4573','4738','2330']:
    x=df[df.sid==s]
    print(s, len(x), 'monotonic', x.sec.is_monotonic_increasing)
    print(x[x.sec>=13*3600+1440].to_string()[:1500])
a=df[df.sec>=13*3600+1500]
print(a.groupby(a.tm.str[:5]).v.agg(['count','sum']).to_string())
