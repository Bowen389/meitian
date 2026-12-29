"""Swing V8. Closing signals, next-open paper trades only."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd

START='2026-12-29'
NAME='波段 V8 · 动态回调排序'


def inputs(d):
    d=d[(d.volume>0)&(d.prev_close>0)&(d.open>0)&(d.close>0)].copy()
    d['bad']=d.name.str.upper().str.contains('ST|退')
    d=d.set_index(['date','code'])
    def get(k):return d[k].unstack()
    r=get('close')/get('prev_close')
    a=r.cumprod()
    idx=r.mean(axis=1).cumprod()
    b=(a>a.rolling(20).mean()).sum(axis=1)/a.count(axis=1)
    D=a.index;K=a.columns[~a.columns.str.startswith(('688','30'))]
    def mat(k):return get(k)[K]
    c=a[K];raw=mat('close');f=c/raw;o=mat('open')*f;h=mat('high')*f;l=mat('low')*f;v=mat('volume')
    m,n,t,u=[c.rolling(i).mean() for i in [5,10,20,60]]
    z=v.rolling(20).mean();q=v/z;y=r[K]-1
    ign=(y>=.045)&(c>o)&(q>=1.8)&((c-l)>=.6*(h-l))&(h>l)
    dist=(q>=2.2)&((y<=-.035)|(((h-np.maximum(o,c))/c.shift()>=.045)&(c<o)))
    w=h.shift().rolling(5).max()/l.shift().rolling(5).min()-1
    bad=mat('bad').eq(True)
    s=(~bad)&(c.count(axis=0)>0)&(c.expanding().count()>=120)&(mat('amount').rolling(20).mean()>=5e7)&(m>n)&(n>t)&(c>m)&(n>=n.shift())&(t>=t.shift())&(c>u)&(ign.shift(3).rolling(20).max()==1)&(dist.rolling(10).max()==0)&((c/c.shift(60)-1).abs()<=.45)&(c/c.shift(60)>=.95)&(v.shift().rolling(5).min()<=.65*z)&(w<=.11)&(c<=1.09*t)&(c<=1.025*m)&(q<=.85)&(y>=-.02)&(y<=.03)
    # Original V4 momentum and tradability
    mom=c/c.shift(20)-1
    s=s&(mom>=0)
    market=(c/c.shift()-1).mean(axis=1)
    ok=idx.iloc[-1]>idx.tail(5).mean()>idx.tail(20).mean() and b.iloc[-1]>=.5 and market.iloc[-1]<.008
    picks=[]
    if ok:
        for code in s.columns[s.iloc[-1]]:
            k=int(np.where(ign[code].iloc[-23:-3])[0][-1])-23
            price=c[code]
            depth=max(0,float((price.iloc[k]-price.iloc[k+1:].min())/(price.iloc[k]-price.iloc[k-1])))
            limit=round(float(raw[code].iloc[-1]),2)
            if limit<=200:
                picks.append(dict(code=code,name=d.loc[(D[-1],code),'name'],limit=limit,
                                  qty=int(20000/limit/100)*100,depth=depth,mom=float(mom[code].iloc[-1])))
    picks.sort(key=lambda x:(-x['mom'],x['code']))
    bars={}
    for code,row in d.loc[D[-1]].iterrows():
        if code not in K: continue
        ref=row.prev_close
        bars[code]=(float(row.open),float(row.close),float(ref),bool(row.bad),
                    row.open>=np.floor(ref*110+.500001)/100-.00001,
                    row.open<=np.floor(ref*90+.500001)/100+.00001,
                    float(m.at[D[-1],code]/c.at[D[-1],code]))
    return bars,picks,bool(ok),float(b.iloc[-1])


def shallow(o):
    return o['depth']<=.750000001


def fill(o,bars):
    c=o['code']
    if c not in bars: return
    op,_,_,bad,up,dn,_=bars[c]
    if bad or up or dn or op>=o['limit']-1e-6: return
    return dict(code=c,name=o['name'],amount=o['qty']*op,qty=o['qty'],
                value=1.,age=0,peak=1.,sell='',shallow=shallow(o))


def mark(p,bars):
    p['age']+=1
    if p['code'] not in bars: return
    op,close,ref,_,_,dn,ma=bars[p['code']]
    if p['sell'] and not dn:
        return p['value']*op/ref*.999-1.001
    p['value']*=close/(op if p['age']==1 else ref)
    v=p['value']
    p['peak']=max(p['peak'],v)
    if not p['sell']:
        if v<=.9: p['sell']='止损'
        elif v>=1.05 and ma*1.085<=1: p['sell']='偏离止盈'
        elif p['peak']>=1.14 and v<=p['peak']*.94: p['sell']='回撤止盈'
        elif p['age']>=9: p['sell']='到期'


def settle(a,bars):
    a['cool']={c:n-1 for c,n in a['cool'].items() if n>1}
    pos=a['positions']
    p=fill(a['order'],bars) if a['order'] else None
    a['order']=None
    if p:
        a['cash']-=p['amount']*1.001
        pos[p['code']]=p
    closed=[]
    for c,p in list(pos.items()):
        net=mark(p,bars)
        if net is not None:
            a['cash']+=p['amount']*(net+1.001)
            closed.append(net)
            if net<0: a['cool'][c]=120
            del pos[c]
    return closed


def choose(a,picks):
    if len(a['positions'])>=5: return
    for o in picks:
        c=o['code']
        if c not in a['positions'] and a['cool'].get(c,0)<=1 and o['qty']*o['limit']*1.001<=a['cash']:
            a['order']=o
            return


def allowed(z):
    return len(z['history'])<2 or sum(r for _,r in z['history'])>0


def prefer(z):
    return len(z['recent'])==5 and sum(z['recent'])>0


def advance(z,day,bars,picks,ok,width):
    z.update(date=day,width=width,market_ok=ok)
    z['history']=[[n+1,r] for n,r in z['history'] if n<29]
    z['history']+=[[0,r] for r in settle(z['shadow'],bars)]
    settle(z['account'],bars)
    for g in z['pending'][:]:
        for o in g.pop('orders',[]):
            p=fill(o,bars)
            if p: g['held'].append(p)
        for p in g['held'][:]:
            net=mark(p,bars)
            if net is not None:
                g['spread']+=net/g['counts'][int(p['shallow'])]*(1 if p['shallow'] else -1)
                g['held'].remove(p)
        if not g['held']:
            z['recent']=(z['recent']+[g['spread']])[-5:]
            z['pending'].remove(g)
    if ok:
        choose(z['shadow'],picks)
        if allowed(z):
            choose(z['account'],sorted(picks,key=lambda x:not shallow(x)) if prefer(z) else picks)
            n=sum(map(shallow,picks))
            if 0<n<len(picks):
                z['pending'].append(dict(orders=picks,held=[],counts=[len(picks)-n,n],spread=0.))
    return z


def scan(cal,day,prev):
    if day==START:
        from pathlib import Path
        import json
        return json.loads(Path(__file__).with_name('swing_seed.json').read_text())
    import market
    days=[d.date().isoformat() for d in cal.sessions_in_range(cal.session_offset(day,-159),day)]
    if not prev or not prev.get('account') or prev['date']!=days[-2]:
        raise ValueError('波段前日账本缺失')
    def fetch(d):
        frame=pd.read_csv(market.package(d,True),dtype={'code':str},float_precision='round_trip')
        if len(frame)<4500 or not frame.date.eq(d).all() or frame.code.duplicated().any():
            raise ValueError('波段日线覆盖异常 '+d)
        return frame
    with ThreadPoolExecutor(max_workers=5) as pool:
        data=pd.concat(pool.map(fetch,days),ignore_index=True)
    return advance(deepcopy(prev),day,*inputs(data))


def status(z):
    if z.get('error'): return '待核验'
    if not z['market_ok']: return '环境关闭'
    if not allowed(z): return '反馈暂停'
    if len(z['account']['positions'])>=5: return '满仓'
    return '浅回调优先' if prefer(z) else '动量排序'


def section(z,table):
    if not z: return []
    lines=['## '+NAME,'']
    if z.get('error'): return lines+['行情或前日账本待核验，暂不发布委托。','']
    a=z['account']
    o=a['order']
    lines += [f"**{status(z)}**　｜　站上 MA20 比例 {z['width']:.2%}　｜　近 5 组浅减深均差 {sum(z['recent'])/5:+.2%}　｜　模拟持仓 {len(a['positions'])}/5",'']
    if o:
        lines+=table(['次日唯一预选','限价（元）','模拟股数','20 日涨幅','启动涨幅回吐'],
                     [[o['code']+' '+o['name'],format(o['limit'],'.2f'),o['qty'],format(o['mom'],'.2%'),format(o['depth'],'.2%')]])
    else: lines+=['次日无新增委托。','']
    if a['positions']:
        lines+=table(['模拟持仓','股数','持有日','次日操作'],[[c+' '+p['name'],p['qty'],p['age'],
                      '开盘卖出 · '+p['sell'] if p['sell'] else '持有'] for c,p in a['positions'].items()])
    return lines+[
        '独立模拟，初始 10 万元，每笔 2 万元，每日最多一笔。按信号日收盘价挂限价，次日仅开盘严格低于限价且未涨跌停时计成交，未成交不递补。','',
        '沪深等权指数高于 MA5 且 MA5 高于 MA20，宽度至少 50%，主板平均涨幅低于 0.8%。独立基础账户近 30 日平仓至少两笔且平均净收益不为正时暂停新增。','',
        '主板非 ST 放量启动后缩量整理，按 20 日涨幅降序。最近 5 组已结束的同日对照中，浅回调平均占优时优先回吐不超过启动日涨幅 75% 的股票。未成交按零计。','',
        '持满 9 日、收盘亏损达 10%、浮盈至少 5% 且高于 MA5 至少 8.5%、最高收盘浮盈达 14% 后从峰值回撤至少 6%，任一触发后次日开盘卖出。停牌或跌停顺延，亏损退出后冷却 120 个交易日。','',
        '历史模拟 2022-07-01 至 2026-12-29，单边成本 0.1%。103 笔，单笔均值 +3.21%，胜率 61.17%，累计 +63.31%，最大回撤 −5.40%，夏普 1.71，2026 年 +8.88%。参数经历史筛选。','']
