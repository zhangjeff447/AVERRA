"""探索：看涨偏斜假设对"买得起"结果的影响。flat=虚值看涨不打折；wing=虚值看涨比平值贵 10%。"""
import importlib.util, json, math
spec=importlib.util.spec_from_file_location('e','./research-workspace/r33/explore_budget.py')
src=open('./research-workspace/r33/explore_budget.py').read().split('out={}')[0]
ns={}; exec(src, ns); r=ns['r']
orig=r.iv
res={}
for tag,fn in (('模型偏斜(−3)',orig),
               ('看涨不打折',lambda i,K,k: k*r.V[i]*(max(1.0,min(1.8,1-3*math.log(K/r.C[i]))) if K>=r.C[i] else min(1.8,1-3*math.log(K/r.C[i])))),
               ('看涨+10%',lambda i,K,k: k*r.V[i]*(1.10 if K>r.C[i] else min(1.8,1-3*math.log(K/r.C[i]))))):
    r.iv=fn
    S=r.summarize(ns['run'](.92)); res[tag]=S
    for n,row in S.items():
        print(tag.ljust(10), n.ljust(14), ' | '.join(f"{p}: n{v['n']} 均{v['mean']:+.1f}% 中{v['median']:+.1f}% 去3{v['mean_ex3']:+.1f}% 账户{v['acct20']:.2f}" for p,v in row.items()))
r.iv=orig
json.dump(res,open('./research-workspace/r33/explore-skew.json','w'),ensure_ascii=False,indent=1)
