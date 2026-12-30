"""V4 stable. Independent paper ledger, signals after close, fills next open."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import io, json, struct, zipfile, time
import numpy as np
import pandas as pd
import requests

START = '2026-12-30'
NAME = 'ETF 轮动 V4 稳健版'
POOL = json.loads(Path(__file__).with_name('etf_pool.json').read_text(encoding='utf8'))
WIDTH = list(POOL)[:26]
OVER = list(POOL)[-5:]
BONDS = ['511360','511010','511260']
GOLD = '518880'
INDEX = '000300'
DOM = [k for k in POOL if k not in OVER+BONDS+[GOLD]]
FEE = .0005

def bars(day):
    dest = Path(__file__).parent/'.data'/('etf4-'+day+'.json')
    if dest.exists():
        return json.loads(dest.read_text())
    stamp = day.replace('-','')
    for attempt in range(3):
        try:
            res = requests.get('https://www.tdx.com.cn/products/data/data/g4day/'+stamp+'.zip',
                               headers={'User-Agent':'Mozilla/5.0'},timeout=25)
            res.raise_for_status()
            rows = {}
            with zipfile.ZipFile(io.BytesIO(res.content)) as z:
                for ex in ('sh','sz'):
                    key = ex+stamp[2:]
                    info, data = z.read(key+'.cod'), z.read(key+'.md1')
                    for off in range(0,len(info),150):
                        rec = info[off:off+150]
                        k = rec[:6].decode('ascii')
                        if (k not in POOL and k!=INDEX) or (ex=='sz')!=k.startswith('1'):
                            continue
                        pos = struct.unpack_from('<H',rec,32)[0]*512
                        prev,op,_,_,cl = struct.unpack_from('<5d',data,pos+4)
                        amt = struct.unpack_from('<d',data,pos+72)[0]
                        if min(prev,cl,op)>0 and (amt>0 or k==INDEX):
                            rows[k] = [prev,op,cl,amt,rec[40:72].split(b'\0')[0].decode('gbk','replace').strip()]
            if len(rows)<300 or not set(WIDTH+OVER+BONDS+[INDEX,GOLD])<=rows.keys():
                raise ValueError(day+' ETF行情不全')
            dest.parent.mkdir(exist_ok=True)
            tmp=dest.with_suffix('.tmp')
            tmp.write_text(json.dumps(rows))
            tmp.replace(dest)
            return rows
        except Exception:
            if attempt==2:
                raise
            time.sleep(attempt+1)

def score(c,n,decay):
    x=np.arange(n)
    w=np.exp(decay*(x-n))
    w/=w.sum()
    x=x-w@x
    y=np.log(c.tail(n).to_numpy().T)
    z=y-(y@w)[:,None]
    slope=z@(x*w)/(x*x@w)
    return pd.Series(slope**3*(x*x@w)/np.maximum(z**2@w,1e-16),index=c.columns)

def plan(c,amount,index,held):
    ret=c.pct_change(fill_method=None)
    vol=ret.tail(20).std()*np.sqrt(252)
    now=c.iloc[-1]
    width=float((now[WIDTH]>c[WIDTH].tail(20).mean()).mean())
    ma=float(index.tail(75).mean())
    gate=bool(index.iloc[-1]>ma and width>=.55)
    liquid=(amount.tail(10).mean(skipna=False)>=1e7)&c.iloc[-60].notna()
    ok=liquid&(now>c.tail(55).mean())&(now>c.iloc[-10])
    eligible=liquid & (ret.tail(60).abs().max(skipna=False)<=.205)
    ranks=amount[DOM].tail(20).mean().where(eligible[DOM]).rank(ascending=False)
    pool=ranks[ranks<=100].index
    if len(pool)<95:
        raise ValueError('动态池不足')
    sc=score(c,40,.05).where(ok)/np.sqrt(vol.clip(lower=.01))
    sc.loc[list(held)]*=1.2
    picks=[]
    if gate:
        for k in sc[pool].sort_values(ascending=False).index:
            if not sc[k]>0:
                break
            if any(POOL[k]==POOL[j] or ret[k].tail(20).corr(ret[j].tail(20))>=.75 for j in picks):
                continue
            picks.append(k)
            if len(picks)==2:
                break
    cap=.3 if width>=.7 else .2
    branch='国内' if picks else '防守'
    if not picks:
        candidates=[k for k in OVER if sc[k]>0 and now[k]>c[k].tail(20).mean()>c[k].tail(60).mean()]
        if candidates:
            picks=[max(candidates,key=sc.get)]
            cap=.4
            branch='海外替补'
    def weight(k,limit):
        return float(limit*min(1,.12/max(vol[k],1e-8)))
    target={k:weight(k,cap) for k in picks}
    defense=score(c,55,0).where(liquid)
    if ok[GOLD] and defense[GOLD]>0:
        target[GOLD]=weight(GOLD,.4)
    bonds=[k for k in BONDS if defense[k]>0]
    if bonds:
        target[max(bonds,key=defense.get)]=float(1-sum(target.values()))
    return dict(target=target,width=width,index=float(index.iloc[-1]),ma=ma,branch=branch,gate=gate)

def advance(prev,row):
    cash=prev['cash']
    q=prev['shares'].copy()
    fills=[]
    for k,n in q.items():
        if abs(prev['close'][k]-row[k][0])>.00051:
            raise ValueError(k+' 除权或参考价变化，须核对份额及分红')
    target=prev.get('pending')
    if target is not None:
        value=cash+sum(n*row[k][1] for k,n in q.items())
        if set(target)!=set(q) or any(abs(q[k]*row[k][1]/value-w)>=.05 for k,w in target.items()):
            want={k:int(value*w/row[k][1]/100)*100 for k,w in target.items()}
            for k in sorted(set(q)|set(want),key=lambda k:(want.get(k,0)>q.get(k,0),k in BONDS+[GOLD],k)):
                delta=want.get(k,0)-q.get(k,0)
                ref,px=row[k][:2]
                if (px/ref-1)*np.sign(delta)>=(.199 if k in ('159915','588000') else .099):
                    fills.append(k+' 开盘受限跳过')
                    continue
                if delta>0:
                    delta=min(delta,int(cash/(px*(1+FEE))/100)*100)
                if delta:
                    cash-=px*(delta+abs(delta)*FEE)
                    q[k]=q.get(k,0)+delta
                    fills.append(f'{k} {delta:+d}份 × {px:.3f}')
    return cash,{k:n for k,n in q.items() if n},fills

def scan(cal,day,prev):
    days=[x.date().isoformat() for x in cal.sessions_in_range(cal.session_offset(day,-74),day)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        window=list(pool.map(bars,days))
    row=window[-1]
    if day==START:
        prev=dict(cash=100000.,shares={})
    if not prev or prev.get('error') or (day!=START and prev['date']!=days[-2]):
        raise ValueError('缺上日账户')
    cash,q,fills=advance(prev,row)
    closes={k:row[k][2] for k in q}
    value=cash+sum(q[k]*closes[k] for k in q)
    due=(len(cal.sessions_in_range(START,day))-1)%5==0
    result=dict(date=day,cash=cash,shares=q,close=closes,equity=value,fills=fills,due=due)
    if due:
        def frame(i):
            return pd.DataFrame([{k:r[i] for k,r in group.items()} for group in window]).reindex(columns=list(POOL))
        c=(frame(2)/frame(0)).cumprod()
        result.update(plan(c,frame(3),pd.Series([r[INDEX][2] for r in window]),q))
        result['pending']=result['target']
    result['names']={k:row[k][4] for k in set(q)|set(result.get('target',{}))}
    return result

PARAMS=[
 ['账户','独立模拟 10 万元，2026-12-30 收盘起每 5 个交易日生成目标，次日开盘先卖后买。100 份整手，单边万五，不自动下单。'],
 ['国内池','研究档案白名单 etf_pool.json。排除 510500、512100。近 60 日收益完整且单日绝对值 ≤20.5%，10 日均额 ≥1000 万，按 20 日均额取前 100。'],
 ['环境','沪深300 收盘 > MA75，固定 26 只权益 ETF 站上 MA20 的比例 ≥55%。宽度不足 70% 每席上限 20%，达到 70% 每席上限 30%。'],
 ['趋势','至少 60 个交易日历史，近 10 日均额 ≥1000 万，收盘 > MA55 且高于 9 个交易日前。价格信号按收盘 / 昨收参考价连乘。'],
 ['排序','40 日对数价格加权回归，权重 exp(−0.05 × 距今日数)。正斜率 × R² ÷ √max(20 日年化波动率, 1%)，原持仓乘 1.2。国内最多 2 只，同组或 20 日收益相关 ≥0.75 跳过。'],
 ['海外','国内无入选才在 513100、513500、513520、513030、513180 中按同一趋势和评分取首名，另需收盘 > MA20 > MA60。上限 40%。'],
 ['防守','518880 须过趋势且 55 日等权对数回归斜率 × R² 为正，上限 40%。余款选 511360、511010、511260 中流动性达标且同一 55 日得分最高的正分品种，否则留现金。'],
 ['调平','权益和黄金上限乘 min(1, 12% / 20 日年化波动率)，波动按 252 日年化。持仓集合相同且各仓偏差均 <5 个百分点则不调平。'],
 ['边界','跨境折溢价及盘口未模拟。开盘受限按约 9.9% 过滤，159915、588000 用 19.9%。缺行情、分红或份额变动待核验时暂停该账户。']
]

def status(x):
    if not x:
        return '待启动'
    if x.get('error'):
        return '待核验'
    return x['branch'] if x['due'] else '非调仓日'

def section(x,table,execution):
    lines=['## ETF 轮动 V4 稳健版','',
           '历史回测 · 2021-01-04 至 2026-10-22，五个调仓起点的指标均值。固定档案有幸存者偏差，收益不并入个股账户。','']
    lines+=table(['累计收益','年化收益','平均最大回撤','夏普'],[['+85.72%','+11.68%','−6.03%','1.66']])
    if not x:
        lines+=['2026-12-30 收盘开始模拟，当前没有调仓指令。','']
    elif x.get('error'):
        lines+=['ETF 行情或账户待核验，暂停发布调仓指令。','']
    else:
        lines+=table(['模拟权益','跟踪收益','现金','今日模拟成交'],[[f"{x['equity']:,.2f}",f"{x['equity']/100000-1:+.2%}",f"{x['cash']:,.2f}",'，'.join(x['fills']) or '无']])
        if x['due']:
            lines += [f"**{execution} 开盘计划** · {status(x)} · 沪深300 {x['index']:.2f} / MA75 {x['ma']:.2f} · 宽度 {x['width']:.2%} · 国内门控{'开' if x['gate'] else '关'}",'']
        else:
            lines += [f'**{execution} 非调仓日，维持原仓。**','']
        q=x['shares']
        rows=[]
        for k in sorted(set(q)|set(x.get('target',{}))):
            w=x.get('target',{}).get(k,0)
            rows.append([k,x['names'][k],q.get(k,0),f'{w:.2%}' if x['due'] else '维持',
                         ('退出' if not w else '按目标调平' if k in q else '新入') if x['due'] else '持有'])
        lines+=table(['代码','基金','持有份额','目标权重','指导'],rows or [['—','现金',0,'100%','空仓']])
    return lines+table(['参数','V4 稳健版执行规则'],PARAMS)
