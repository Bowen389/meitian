"""Publish the latest completed Shanghai session and replay gaps chronologically."""
import argparse
from copy import deepcopy
import datetime as dt
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import dragon
import engine
import lhb_extra
import market
import report
import fore_feed
import rebound41
import swing
import breaktop
import pullback
import etf_v4
import etf_e6
import w2s_combob
from sessions import calendar

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Shanghai")
START = "<!-- daily-start -->"
END = "<!-- daily-end -->"


def read(path):
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else None


def write(path, text):
    tmp = path.with_suffix(path.suffix+".tmp")
    tmp.write_text(text,encoding="utf8")
    tmp.replace(path)


def serialize(view):
    return json.dumps(view,ensure_ascii=False,indent=2,allow_nan=False)+"\n"


def home(root, body):
    path = root / "README.md"
    current = path.read_text(encoding="utf8") if path.exists() else START+"\n"+END+"\n"
    if current.count(START)!=1 or current.count(END)!=1 or current.index(END)<current.index(START):
        raise ValueError("README 日报标记异常")
    return current.split(START)[0]+START+"\n\n"+body.rstrip()+"\n\n"+END+current.split(END)[1]


def publish(root, view):
    day = view["date"]
    directory = root / "reports"
    directory.mkdir(exist_ok=True)
    payload = serialize(view)
    body = report.render(view)
    front = home(root,report.render(view,home=True))
    for name in (day,"latest"):
        write(directory / (name+".json"),payload)
        write(directory / (name+".md"),body)
    write(root / "README.md",front)


def unresolved(root, day):
    # Never issue an empty order list on a download failure or substitute stale prices.
    latest = read(root / "reports" / "latest.json")
    stamp = latest.get("date","") if latest else ""
    text = (f"# 机构净买、首板低开与龙空龙日报 · {day} 数据待核验\n\n"
            "本次扫描未能完成。请等待补扫，不能据此判断各策略没有预选。\n\n")
    current = bool(stamp and stamp==day and not latest.get("error"))
    if current:
        # Keep the last valid quote set for this date, explicitly annotated.
        latest["retry_pending"] = True
        if latest.get("fore"):
            latest["fore"]["retry_pending"] = True
        publish(root, latest)
        return
    reports = root / "reports"
    reports.mkdir(exist_ok=True)
    stamp = ((latest or {}).get("last_good") or stamp)
    for front in (True,False):
        prefix = "reports/" if front else ""
        body = text+(f"[上次成功归档 · {stamp}]({prefix}{stamp}.md)\n" if stamp else "")
        if front:
            write(root / "README.md", home(root,body))
        else:
            write(reports / "latest.md",body)
    write(reports / "latest.json", serialize(dict(date=day,error="数据待核验",last_good=stamp)))


def effective_day(cal, now):
    local = now.astimezone(TZ)
    date = local.date()
    if local.time()<dt.time(17,10):
        date -= dt.timedelta(days=1)
    return cal.date_to_session(date.isoformat(),direction="previous").date().isoformat()


def next_day(cal, day):
    return cal.next_session(day).date().isoformat()


def scan_day(cal, day, previous, recovered=False):
    if previous and previous["next_session"] != day:
        raise ValueError("前一交易日归档与交易日历不一致")
    snap = market.verified_snapshot(day)
    screen,quotes = market.scan_market(day,cal,snap)
    if previous is None:
        if day != engine.ANCHOR:
            raise ValueError("缺少起始日快照")
        state, records = engine.initial_state(), {}
    else:
        changes = market.actions(previous,day,quotes)
        state, records = engine.advance(previous,day,quotes,changes)
    view = engine.attach(screen,state,records)
    view["estimated_actions"] = sorted({e["code"] for rec in records.values()
        for e in rec["exits"] if e.get("adjustment_source")=="参考前收差额估算"})
    view["recovered"] = recovered
    try:
        has_20cm = any(
            str(r.get("SECURITY_CODE") or "").startswith(lhb_extra.BOARD_20CM)
            for r in (snap.get("overview") or [])
        )
        broad_q = quotes
        if has_20cm:
            try:
                broad_q = market.bars(day, broad=True)
            except Exception:
                logging.warning("%s 20cm 日线读取失败，回退披露收盘价", day)
        hs300_ok = lhb_extra.fetch_hs300_above_ma20(day) if snap.get("overview") else None
        view["lhb_extra"] = lhb_extra.scan(day, snap, quotes, broad_q, previous, view, hs300_ok)
    except Exception:
        logging.exception("%s 龙虎榜扩展待核验", day)
        view["lhb_extra"] = dict(date=day, error="龙虎榜扩展待核验")
    return report.prepare(view,next_day(cal,day))


def complete(view):
    return bool(view and view.get("tracker") and not view.get("error")
                and (view.get("fore") or {}).get("account"))


def combined(cal, day, previous, saved, recovered=False):
    """Independent failure paths. Never roll a missing account forward as flat."""
    if previous and previous["next_session"] != day:
        raise ValueError("前一交易日归档与交易日历不一致")
    if saved and saved.get("date") != day:
        raise ValueError("当日归档日期不一致")
    saved = saved or {}
    try:
        if previous and not previous.get("tracker"):
            raise RuntimeError("机构账户前一交易日待补")
        view = scan_day(cal, day, previous, recovered)
    except Exception:
        logging.exception("%s 机构净买待核验", day)
        if saved.get("tracker"):
            view = {k: v for k, v in saved.items() if k != "fore"}
            view["retry_pending"] = True
        else:
            view = dict(date=day, issues=[], institution_error=True, recovered=recovered)
            # The existing dragon scan normally runs in scan_market. If the
            # disclosure tables are late, its day bars can still be read.
            try:
                days, quotes = market.load_window(day, cal)
                view["dragon"] = dragon.scan_dragon(day, days, quotes)
            except Exception:
                logging.exception("%s 龙空龙日线待核验", day)
                if saved.get("dragon"):
                    view.update(dragon=saved["dragon"], retry_pending=True)
                else:
                    view["dragon_error"] = True
    try:
        if previous and not previous.get("fore", {}).get("account"):
            raise RuntimeError("首板账户前一交易日待补")
        view["fore"] = fore_feed.scan(cal, day, previous["fore"] if previous else None)
    except Exception:
        logging.exception("%s 首板低开待核验", day)
        prior = saved.get("fore", {})
        if prior.get("account"):
            view["fore"] = dict(prior, retry_pending=True)
        else:
            view["fore"] = dict(date=day, error="首板数据待核验")
    if day >= rebound41.START:
        try:
            prior = (previous or {}).get("rebound41") if day > rebound41.START else None
            view["rebound41"] = rebound41.scan(cal, day, prior)
        except Exception:
            logging.exception("%s 龙回头待核验", day)
            old = saved.get("rebound41", {})
            view["rebound41"] = (dict(old, retry_pending=True) if old.get("account")
                                 else dict(date=day, error="龙回头数据待核验"))
    if day >= swing.START:
        try:
            view["swing"] = swing.scan(cal,day,(previous or {}).get("swing"))
        except Exception:
            logging.exception("%s 波段待核验",day)
            view["swing"] = dict(date=day,error="波段待核验")
    if day >= breaktop.START:
        try:
            view["breaktop"] = breaktop.scan(cal, day, (previous or {}).get("breaktop"))
        except Exception:
            logging.exception("%s 断板高开过顶待核验", day)
            old = saved.get("breaktop", {})
            view["breaktop"] = (dict(old, retry_pending=True) if old.get("account")
                                else dict(date=day, error="断板 V1 数据待核验"))
    if day >= pullback.START:
        try:
            view["pullback"] = pullback.scan(cal, day, (previous or {}).get("pullback"))
        except Exception:
            logging.exception("%s 反包待核验", day)
            view["pullback"] = dict(date=day, error="反包待核验")
    if day >= etf_v4.START:
        prior = (previous or {}).get("etf_v4")
        if prior and prior.get("error"):
            prior = prior.get("checkpoint")
        try:
            first = cal.next_session(prior["date"]) if prior else etf_v4.START
            for session in cal.sessions_in_range(first, day):
                prior = etf_v4.scan(cal, session.date().isoformat(), prior)
            view["etf_v4"] = prior
        except Exception:
            logging.exception("%s ETF 待核验", day)
            old = saved.get("etf_v4")
            view["etf_v4"] = (old if old and not old.get("error") else
                              dict(date=day,error="ETF 待核验",checkpoint=prior))
    if day >= etf_e6.START:
        prior_e6 = (previous or {}).get("etf_e6")
        if prior_e6 and prior_e6.get("error"):
            prior_e6 = prior_e6.get("checkpoint")
        try:
            first_e6 = cal.next_session(prior_e6["date"]) if prior_e6 else etf_e6.START
            for session in cal.sessions_in_range(first_e6, day):
                prior_e6 = etf_e6.scan(cal, session.date().isoformat(), prior_e6)
            view["etf_e6"] = prior_e6
        except Exception:
            logging.exception("%s ETF E6-A 待核验", day)
            old_e6 = saved.get("etf_e6")
            view["etf_e6"] = (old_e6 if old_e6 and not old_e6.get("error") else
                              dict(date=day, error="ETF E6-A 待核验", checkpoint=prior_e6))
    if day >= w2s_combob.START:
        try:
            view["w2s_combob"] = w2s_combob.scan(cal, day)
        except Exception:
            logging.exception("%s Combo B 弱转强待核验", day)
            view["w2s_combob"] = dict(date=day, error="Combo B 弱转强待核验")
    return report.prepare(view, next_day(cal, day))


def update(root, cal, day):
    directory = root / "reports"
    latest = read(directory / "latest.json")
    if day < engine.ANCHOR or (latest and latest["date"] > day):
        raise ValueError("此次日期早于已发布的最新交易日")
    prior, pending = None, [day]
    while pending[-1] > engine.ANCHOR:
        prev = cal.previous_session(pending[-1]).date().isoformat()
        saved = read(directory / (prev+".json"))
        if (complete(saved)
                and (prev < swing.START or saved.get("swing", {}).get("account"))
                and (prev < rebound41.START or saved.get("rebound41", {}).get("account"))
                and (prev < pullback.START or saved.get("pullback", {}).get("account"))
                and (prev < breaktop.START or saved.get("breaktop", {}).get("account"))):
            if saved["date"] != prev or saved["tracker"]["date"] != prev or saved["fore"]["date"] != prev:
                raise ValueError("历史账本日期不一致")
            prior = saved
            break
        pending.append(prev)
    for d in reversed(pending):
        archived = read(directory / (d+".json"))
        view = combined(cal, d, prior, archived, d != day)
        publish(root, view)
        prior = view
    return prior


def check(root,cal):
    """Recreate both reports from the committed snapshot without fetching prices."""
    directory = root / "reports"
    view = read(directory / "latest.json")
    if not view or view.get("error"):
        raise RuntimeError("缺少有效日报")
    day = view["date"]
    if next_day(cal,day) != view["next_session"]:
        raise ValueError("执行日与交易日历不符")
    check_view = report.prepare(deepcopy(view),view["next_session"])
    expected = set() if view.get("institution_error") else set(engine.MODELS)
    if "fore" not in view or view["fore"]["date"] != day:
        raise ValueError("首板日报缺失或日期不一致")
    if view.get("dragon") and view["dragon"].get("date") != day:
        raise ValueError("龙空龙日报日期不一致")
    pb = view.get("pullback", {})
    if day >= pullback.START and (pb.get("date") != day or not pb.get("account")):
        raise RuntimeError("反包待核验")
    bt = view.get("breaktop", {})
    if day >= breaktop.START and (bt.get("date") != day or not bt.get("account")
                                  or bt.get("retry_pending")):
        raise RuntimeError("断板高开过顶 V1 等待复核")
    sw = view.get("swing")
    if sw and (sw.get("date") != day or not sw.get("account")):
        raise RuntimeError("波段待核验")
    rb = view.get("rebound41")
    if rb and (rb.get("date") != day or not rb.get("account") or rb.get("retry_pending")):
        raise RuntimeError("龙回头 V4.1 等待复核")
    if check_view != view or set(view["strategies"]) != expected:
        raise ValueError("预选与版本状态不一致")
    if read(directory/(day+".json"))!=view:
        raise ValueError("归档与最新快照不一致")
    for name in (day,"latest"):
        if (directory/(name+".md")).read_text(encoding="utf8")!=report.render(view):
            raise ValueError("Markdown 与预选不一致")
    if (root/"README.md").read_text(encoding="utf8")!=home(root,report.render(view,home=True)):
        raise ValueError("首页未同步")
    print(day, view["next_session"], "institution", len(view["opening_plan"]),
          "FORE C+N7", len(view["fore"].get("opening_plan", [])))
    if not complete(view) or view.get("retry_pending") or view["fore"].get("retry_pending"):
        raise RuntimeError("部分扫描待补，独立成功的结果已保留")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args()
    cal = calendar()
    if args.check:
        check(ROOT,cal)
        return
    now = dt.datetime.now(TZ)
    day = effective_day(cal,now)
    last = read(ROOT/"reports"/"latest.json") or {}
    if day < last.get("date",""):
        print("保持更新的归档")
        return
    # Do not replace a valid report on a market holiday, except the next-morning retry.
    if day != now.date().isoformat() and day == last.get("date") and not last.get("error"):
        morning = now.time()<dt.time(17,10) and (now.date()-dt.date.fromisoformat(day)).days==1
        if not morning:
            check(ROOT,cal)
            return
    try:
        update(ROOT,cal,day)
    except Exception:
        unresolved(ROOT,day)
        raise
    check(ROOT,cal)


if __name__=="__main__":
    main()
