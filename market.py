"""Fetch the three public disclosure tables and unadjusted daily bars."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import math
from pathlib import Path
import struct
import time
import zipfile

import requests

import dragon
import engine

ROOT = Path(__file__).resolve().parent / ".data"
ENDPOINT = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORTS = {"overview": "RPT_DAILYBILLBOARD_DETAILS",
           "buy": "RPT_BILLBOARD_DAILYDETAILSBUY",
           "sell": "RPT_BILLBOARD_DAILYDETAILSSELL"}
IDENTITY = ("SECURITY_CODE", "TRADE_DATE", "TRADE_ID", "CHANGE_TYPE", "EXPLANATION")
FIELDS = {"overview": IDENTITY + ("SECURITY_NAME_ABBR", "CLOSE_PRICE", "CHANGE_RATE",
                                  "ACCUM_AMOUNT", "TURNOVERRATE", "BUY_SEAT_NEW", "SELL_SEAT_NEW",
                                  "BUY_SEAT", "SELL_SEAT")}
for side in ("buy", "sell"):
    FIELDS[side] = IDENTITY + ("OPERATEDEPT_NAME", "OPERATEDEPT_CODE", "BUY", "SELL", "NET")


def number(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)


def fetch_report(report, date, field="TRADE_DATE"):
    expected, pages = None, None
    rows = []
    page = 1
    while True:
        params = {"reportName":report, "columns":"ALL", "pageSize":500, "pageNumber":page,
                  "sortColumns":"SECURITY_CODE", "sortTypes":"1", "filter":f"({field}='{date}')"}
        r = requests.get(ENDPOINT, params=params, timeout=35,
                         headers={"User-Agent":"Mozilla/5.0","Referer":"https://data.eastmoney.com/"})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result")
        if not payload.get("success") or not isinstance(result, dict):
            raise RuntimeError("披露暂未取得 " + report)
        if expected is None:
            expected, pages = result["count"], result["pages"]
        if (expected, pages) != (result["count"], result["pages"]):
            raise RuntimeError("披露分页期间发生变动")
        rows.extend(result.get("data") or [])
        if page >= pages:
            break
        page += 1
    if not rows or len(rows) != expected or not all(str(x.get(field,""))[:10]==date for x in rows):
        raise RuntimeError("披露日期不符或数据不全 " + report)
    return rows


def snapshot(day):
    # Ignore other fields, including performance measures calculated after the signal.
    return {part: [{k:r.get(k) for k in FIELDS[part]} for r in fetch_report(report,day)]
            for part,report in REPORTS.items()}


def signature(snap):
    return {k:sorted(json.dumps(r,sort_keys=True) for r in snap[k]) for k in REPORTS}


def verified_snapshot(day):
    first = snapshot(day)
    time.sleep(15)
    second = snapshot(day)
    if signature(first) != signature(second):
        raise RuntimeError("龙虎榜两次快照不一致")
    return second


def validate(day, snap):
    """Quarantine the entire name on a missing side or mismatched anonymous row."""
    if not all(isinstance(snap.get(k), list) and snap[k] for k in REPORTS):
        raise RuntimeError("龙虎榜三表不完整")
    data = {part: defaultdict(list) for part in REPORTS}
    for part in REPORTS:
        for r in snap[part]:
            code = str(r.get("SECURITY_CODE", "")).strip()
            data[part][code].append(r)
    for side in ("buy","sell"):
        if not data[side].keys() & data["overview"].keys():
            raise RuntimeError("龙虎榜席位无法匹配概览")
    isolated = []
    for code in sorted(set().union(*data.values())):
        if not code.startswith(engine.MAIN) or len(code)!=6 or not code.isdigit():
            continue
        over = data["overview"][code]
        names = {str(r.get("SECURITY_NAME_ABBR") or "").strip() for r in over}
        name = next(iter(names)) if len(names)==1 else ""
        try:
            if not name:
                raise ValueError("缺少或冲突的股票标识")
            groups = {engine.key(r,day):r for r in over}
            if len(groups) != len(over):
                raise ValueError("重复披露")
            if len({(r.get("CLOSE_PRICE"),r.get("CHANGE_RATE")) for r in over}) != 1:
                raise ValueError("同股收盘数据不一致")
            for side,label in (("buy","买榜"),("sell","卖榜")):
                detail = defaultdict(list)
                for r in data[side][code]:
                    detail[engine.key(r,day)].append(r)
                if detail.keys() != groups.keys():
                    raise ValueError(label+"披露组缺失或不一致")
                for key, rows in detail.items():
                    mask = groups[key].get(side.upper()+"_SEAT_NEW")
                    if mask is None:
                        mask = groups[key].get(side.upper()+"_SEAT")
                    mask = str(mask or "")
                    if len(mask)!=len(rows) or set(mask)-set("123"):
                        raise ValueError(label+"席位数不符")
                    seen = set()
                    for r in rows:
                        dept = str(r.get("OPERATEDEPT_NAME") or "").strip()
                        fields = ("BUY","SELL") if code.startswith("0") and side=="buy" else (side.upper(),)
                        if not dept or any(not number(r.get(f)) or r[f]<0 for f in fields):
                            raise ValueError(label+"席位数据缺失")
                        fp = (dept,r.get("OPERATEDEPT_CODE"),r.get("BUY"),r.get("SELL"),r.get("NET"))
                        if fp in seen:
                            raise ValueError(label+"席位记录重复")
                        seen.add(fp)
        except (KeyError,TypeError,ValueError) as exc:
            isolated.append(dict(code=code,name=name,why=str(exc)))
    return isolated


def unpack(data, day, broad=False):
    ymd = day.replace("-", "")
    rows = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for market, minimum in (("sh",10000),("sz",3000)):
            base = market + ymd[2:]
            cod, md = z.read(base+".cod"), z.read(base+".md1")
            if len(cod)%150 or len(md)%512 or len(cod)//150 != len(md)//512:
                raise ValueError("通达信日包长度异常")
            valid = 0
            for off in range(0,len(cod),150):
                rec = cod[off:off+150]
                code = rec[:6].rstrip(b"\0 ").decode("ascii")
                idx = struct.unpack_from("<H",rec,32)[0]*512
                prev, op, high, low, close = struct.unpack_from("<5d",md,idx+4)
                if close <= 0:
                    continue
                valid += 1
                if not (code.startswith(engine.MAIN + (("688","300","301") if broad else ())) and (market=="sz") == code.startswith(("0","3"))):
                    continue
                name = rec[40:72].split(b"\0")[0].decode("gbk").strip()
                vol = struct.unpack_from("<Q",md,idx+56)[0]
                amount = struct.unpack_from("<d",md,idx+72)[0]
                rows.append([day,market,code,name,prev,op,high,low,close,vol,amount])
            if valid <= minimum:
                raise ValueError("通达信日包市场数据不全")
    return rows


def package(day, broad=False):
    ROOT.mkdir(parents=True,exist_ok=True)
    path = ROOT / (("swing-" if broad else "")+day+".csv")
    if path.is_file():
        return path
    url = "https://www.tdx.com.cn/products/data/data/g4day/"+day.replace("-","")+".zip"
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=40, headers={"User-Agent":"Mozilla/5.0"})
            r.raise_for_status()
            rows = unpack(r.content,day,True) if broad else unpack(r.content,day)
            break
        except (requests.RequestException,ValueError,zipfile.BadZipFile,KeyError,struct.error):
            if attempt == 2:
                raise
            time.sleep(2+attempt)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w",newline="",encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["date","market","code","name","prev_close","open","high","low","close","volume","amount"])
        writer.writerows(rows)
    tmp.replace(path)
    return path


def bars(day, broad=False):
    result = {}
    with package(day, broad=broad).open(encoding="utf-8-sig",newline="") as f:
        for row in csv.DictReader(f):
            code = row["code"]
            if row["date"]!=day or code in result:
                raise ValueError("重复或日期不符的日线 "+day)
            for k in ("open","high","low","close","volume","amount","prev_close"):
                row[k] = float(row[k])
                if not number(row[k]):
                    raise ValueError("日线数值异常 "+day)
            result[code] = row
    if not result:
        raise ValueError("日线为空 "+day)
    return result


def load_window(day, cal, span=dragon.HISTORY_SPAN, today_quotes=None):
    """Fetch and load `span` trading days ending at `day` using the TDX g4day cache."""
    first = cal.session_offset(day, 1 - span)
    days = [d.date().isoformat() for d in cal.sessions_in_range(first, day)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(package, days))
    quotes_by_day = {}
    for d in days:
        quotes_by_day[d] = today_quotes if (d == day and today_quotes is not None) else bars(d)
    return days, quotes_by_day


def scan_market(day, cal, snap):
    isolated = validate(day, snap)
    skip = {r["code"] for r in isolated}
    codes = {r["SECURITY_CODE"] for r in snap["buy"]
             if str(r.get("SECURITY_CODE")).startswith(engine.MAIN)
             and str(r.get("OPERATEDEPT_NAME")).strip()=="机构专用"} - skip
    history = {c:[] for c in codes}
    features, loaded = {},set()
    today = bars(day)
    for c in list(history):
        if c in today and engine.blocked_name(today[c]["name"]):
            skip.add(c)
            del history[c]
    for span in (10,30,120):
        if not history:
            break
        first = cal.session_offset(day, 1-span)
        days = [d.date().isoformat() for d in cal.sessions_in_range(first,day)
                if d.date().isoformat() not in loaded]
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(package,days))
        for d in reversed(days):
            quotes = today if d==day else bars(d)
            for c, rows in history.items():
                rows.insert(0,quotes.get(c))
        loaded.update(days)
        for c,rows in list(history.items()):
            f = engine.make_features(rows)
            if f:
                features[c] = f
                del history[c]
            elif not engine.usable(rows[-1]):
                del history[c]
    view = engine.scan(day,snap,features,[dict(code=c) for c in skip])
    view["issues"].extend(isolated)
    view["source_counts"] = {k:len(snap[k]) for k in REPORTS}
    days, quotes_by_day = load_window(day, cal, dragon.HISTORY_SPAN, today_quotes=today)
    view["dragon"] = dragon.scan_dragon(day, days, quotes_by_day)
    return view,today


def actions(previous, day, quotes):
    state = previous["tracker"]
    accounts = [state["monitor"], *state["accounts"].values()]
    changed = {c for a in accounts for c,p in a["positions"].items()
               if engine.usable(quotes.get(c)) and abs(p["mark"]-quotes[c]["prev_close"])>.0051}
    if not changed:
        return {}
    try:
        rows = fetch_report("RPT_SHAREBONUS_DET",day,"EX_DIVIDEND_DATE")
    except (requests.RequestException,KeyError,ValueError,RuntimeError,TypeError):
        return {}
    hits = defaultdict(list)
    for r in rows:
        code = r.get("SECURITY_CODE")
        if code in changed and str(r.get("NOTICE_DATE") or "9999")[:10]<=day:
            amounts = [r.get(k) or 0 for k in ("PRETAX_BONUS_RMB","BONUS_RATIO","IT_RATIO")]
            if all(number(x) and x>=0 for x in amounts) and any(amounts):
                hits[code].append(r)
    return {c:rs[0] for c,rs in hits.items() if len(rs)==1}
