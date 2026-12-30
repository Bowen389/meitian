"""反包 V4 扩展版，独立纸上账户。价格以分存储，现金以元存储。"""
import json
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd

START = "2026-12-29"
NAME = "反包 V4 扩展版 · 进二退一 / 进一退一"


def signals(f):
 assert not f.duplicated(['date','code']).any()
 dates=np.sort(f.date.unique());codes=np.sort(f.code.unique())
 i=np.searchsorted(dates,f.date);j=np.searchsorted(codes,f.code)
 def mat(x,dtype=float,fill=np.nan):
  a=np.full((len(dates),len(codes)),fill,dtype=dtype);a[i,j]=x;return a
 O,H,L,C,PC,A=[mat(f[k]) for k in ['o','h','l','c','pc','amount']]
 S=mat(f.name.str.contains('ST|退',case=False,na=True),bool,True)
 N=mat(f.name,object,'')
 del f
 def lag(x,k=1):
  y=np.roll(x,k,axis=0);y[:k]=False if x.dtype==bool else np.nan;return y
 def roll(x,k,op='mean',m=None):return getattr(pd.DataFrame(x).rolling(k,min_periods=m),op)().values
 P=lag(C);R=(C-P)/P;valid=np.isfinite(C);ok=valid&~S
 B=np.nansum(ok&(C>PC),axis=1)/ok.sum(axis=1)
 up=(C>=np.floor(P*1.1+.500001))&valid
 with np.errstate(invalid='ignore',divide='ignore'):
  lo=lag(roll(L,60,'min',20));hi=lag(roll(H,60,'max',20))
  zt=up&~lag(up)&(L<np.floor(P*1.1+.500001))&(hi>lo)&((P-lo)/(hi-lo)<=.5)
  am=roll(A,20)
  by=(R>=.05)&(R<=.112)&((C-O)>=.035*P-1e-8)&(A>=2*lag(am))&((C-L)>=.75*(H-L))&(H>L)
 init=zt|by
 u=(valid.cumsum(0)>=60)&ok&(C>=300)&(am>=3e7)&(roll((abs(R)<=.112),3,'sum')==3)&(C<O)&(R<=-.005)&(R>=-.045)&(lag(roll(init,17,'max'),3)>0)
 r1=lag(R);r2=lag(R,2)
 t1=u&(r2>=.005)&(r2<=.045)&(r1>=.005)&(r1<=.045)&(C>lag(C,3))
 p2=u&(r1>=.01)&(r1<=.05)&(C>lag(C,2))
 j=np.flatnonzero((t1|p2)[-1])
 d=pd.DataFrame(dict(j=j,bias=C[-1,j]/C[-20:,j].mean(0)-1,
     vol=pd.DataFrame(R[-20:,j]).std(skipna=False).values,
     amt=A[-1,j]/1e8,ratio=A[-1,j]/A[-2,j]))
 ranks=[d[k].rank(pct=True,ascending=k!='ratio').fillna(1) for k in ['bias','vol','amt','ratio']]
 d['score']=100*(1-sum(ranks)/4)
 rows=[]
 for r in d.nlargest(2,'score').itertuples():
    k=r.j
    age=4+int(init[-4:-21:-1,k].argmax())
    settle=float(A[-3:,k].mean()/A[-age,k])
    trig=int(H[-1,k])+1
    close=int(C[-1,k])
    dist=trig/close-1
    retreat=float((P[-1,k]-close)/(P[-1,k]-C[-4 if t1[-1,k] else -3,k]))
    reason=[]
    if settle<.30: reason.append('成交额不足')
    if not (dist>=.025-1e-10 or (age<=11 and (B[-1]<=.2 or B[-1]>=.7))):
        reason.append('距离及时间环境未通过')
    ceiling=min(trig*101//100,(110*close+50)//100-2,(1095*close-1)//1000)
    if trig>ceiling or trig*1.0003>20000: reason.append('无可交易价格')
    rows.append(dict(code=str(codes[k]),name=str(N[-1,k]),score=round(r.score,4),
        pattern='重合' if t1[-1,k] and p2[-1,k] else '进二退一' if t1[-1,k] else '进一退一',
        age=age,settle=settle,dist=dist,retreat=retreat,close=close,trig=trig,
        ceiling=ceiling,hold=2 if retreat>=.5-1e-10 else 1,reason='、'.join(reason)))
 return dict(date=str(dates[-1]),breadth=float(B[-1]),rows=rows)


def advance(prev, view, quotes):
    day=view['date']
    acct=deepcopy(prev['account'])
    trades=[]
    held=acct['positions']
    for p in prev['orders']:
        q=quotes.get(p['code'])
        if not q or q['bad'] or q['pc']!=p['close'] or q['o']<=(90*q['pc']+50)//100:
            continue
        price=max(q['o'],p['trig'])
        if price>p['ceiling'] or q['h']<price:
            continue
        qty=int(min(20000,acct['cash'])//(price*1.0003))*100
        if not qty: continue
        cost=qty*price/100*1.0003
        acct['cash']-=cost
        held.append(dict(code=p['code'],name=p['name'],buy=day,price=price,qty=qty,
                         cost=cost,mark=price,left=p['hold']))
    for p in held[:]:
        q=quotes.get(p['code'])
        if p['buy']!=day: p['left']=max(0,p['left']-1)
        if not q: continue
        p['mark']=q['c']
        if p['left']==0 and q['c']>(90*q['pc']+50)//100:
            paid=p['qty']*q['c']/100*.9992
            acct['cash']+=paid
            trades.append(dict(code=p['code'],name=p['name'],price=q['c'],pnl=paid-p['cost']))
            held.remove(p)
    acct['equity']=acct['cash']+sum(p['qty']*p['mark']/100 for p in held)
    for r in view['rows']:
        if any(p['code']==r['code'] for p in held): r['reason']='已持仓'
    orders=[r for r in view['rows'] if not r['reason']][:5-len(held)]
    return dict(view,account=acct,orders=orders,sold=trades)


def scan(cal,day,prev):
    if day==START:
        return json.loads(Path(__file__).with_name('pullback_seed.json').read_text(encoding='utf8'))
    import market
    days=[d.date().isoformat() for d in cal.sessions_in_range(cal.session_offset(day,-159),day)]
    if not prev or prev['date']!=days[-2]:
        raise ValueError('反包前日账本缺失')
    def fetch(d):
        f=pd.read_csv(market.package(d,True),dtype={'code':str},float_precision='round_trip')
        f=f[f.code.str.startswith(('60','00'))]
        if len(f)<2800 or not f.date.eq(d).all() or f.code.duplicated().any():
            raise ValueError('反包行情异常 '+d)
        f=f[(f.volume>0)&(f.amount>0)&(f.low>0)&(f.open>0)&(f.prev_close>0)].copy()
        for a,b in zip(['pc','o','h','l','c'],['prev_close','open','high','low','close']):
            f[a]=(f[b]*100).round().astype(int)
        return f
    with ThreadPoolExecutor(max_workers=5) as pool:
        frames=list(pool.map(fetch,days))
    last=frames[-1].copy()
    last['bad']=last.name.str.contains('ST|退',case=False)
    return advance(prev,signals(pd.concat(frames,ignore_index=True)),last.set_index('code').to_dict('index'))


def section(v,table,execution):
    if not v: return []
    lines=['## '+NAME,'','**历史模拟收益 · 截至 2026-12-29**','']
    lines+=table(['起始','笔数','单笔净均值','胜率','累计收益','最大回撤','夏普'],[
        ['2022-07',174,'+1.76%','59.77%','+59.19%','−3.75%','1.93'],
        ['2024-01',116,'+2.49%','67.24%','+55.77%','−2.56%','2.86'],
        ['2026-01',36,'+2.01%','72.22%','+14.27%','−1.32%','2.45']])
    if v.get('error'): return lines+['行情或账本待核验，暂停生成指导。','']
    a=v['account']
    lines += [f"**{execution} 盘中指导**　｜　上涨广度 {v['breadth']:.2%}　｜　"+('条件预选 '+str(len(v['orders']))+' 只' if v['orders'] else '无新增委托，不递补'), '']
    rows=[]
    for r in v['rows']:
        ok=r in v['orders']
        rows.append([r['code']+' '+r['name'],r['pattern'],f"{r['age']}日",f"{r['dist']:.2%}",f"{r['settle']:.2%}",f"{r['retreat']:.2%}",
                     f"{r['trig']/100:.2f}" if ok else '—',f"{r['ceiling']/100:.2f}" if ok else '—',
                     f"触发买，买后第{r['hold']}日收盘卖" if ok else '跳过 · '+(r['reason'] or '仓满')])
    lines+=table(['股票','形态','距启动','突破距离','成交额保留','回吐','触发价','开盘上限','指导'],rows or [['无候选']+['—']*8])
    lines+=table(['环节','执行条件'],[
        ['筛选','低位首板或放量大阳后，联合池排名前二。近三日均额至少为启动日的 30%。突破距离 ≥2.5%，或距启动 ≤11 日且广度 ≤20% 或 ≥70%。'],
        ['买入','仅下一交易日突破调整日高点 0.01 元触发。开盘超上限、跌停开盘、除权参考价变化或风险警示均跳过。高开过触发价按开盘价模拟。'],
        ['卖出','回吐前段涨幅 ≥50% 持有两个交易日，否则一个交易日。形态重合按两日涨幅算。收盘跌停或停牌顺延。'],
        ['资金','独立模拟 10 万元，每笔最多 2 万元，每天最多两笔，最多五仓。历史含佣金和印花税，未计滑点。日线触价不保证成交。']])
    lines+=table(['跟踪起点','模拟权益','跟踪收益','持仓','本日卖出'],[['2026-12-29 收盘',f"{a['equity']:,.2f}",f"{a['equity']/100000-1:+.2%}",len(a['positions']),'、'.join(f"{p['name']} {p['pnl']:+.2f}元" for p in v['sold']) or '无']])
    if a['positions']:
        lines+=table(['持仓','买入日','买价','股数','下一交易日'],[[p['code']+' '+p['name'],p['buy'],f"{p['price']/100:.2f}",p['qty'],'收盘卖出，跌停顺延' if p['left']<=1 else '继续持有'] for p in a['positions']])
    return lines
