"""Publish the latest completed Shanghai session and replay gaps chronologically."""
import argparse
from copy import deepcopy
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import engine
import market
import report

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
    text = (f"# 机构净买日报 · {day} 数据待核验\n\n"
            "本次扫描未能完成。请等待补扫，不能据此判断三版没有预选。\n\n")
    current = bool(stamp and stamp==day and not latest.get("error"))
    if current:
        # Keep the last valid quote set for this date, explicitly annotated.
        latest["retry_pending"] = True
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
    return report.prepare(view,next_day(cal,day))


def update(root, cal, day):
    directory = root / "reports"
    latest = read(directory / "latest.json")
    if day<engine.ANCHOR or (latest and latest["date"]>day):
        raise ValueError("此次日期早于已发布的最新交易日")
    prior, pending = None, [day]
    while pending[-1] > engine.ANCHOR:
        prev = cal.previous_session(pending[-1]).date().isoformat()
        saved = read(directory / (prev+".json"))
        if saved and saved.get("tracker") and not saved.get("error"):
            if saved["date"] != prev or saved["tracker"]["date"] != prev:
                raise ValueError("历史账本日期不一致")
            prior = saved
            break
        pending.append(prev)
    for d in reversed(pending):
        view = scan_day(cal,d,prior,d!=day)
        publish(root,view)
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
    if check_view!=view or set(view["strategies"])!=set(engine.MODELS):
        raise ValueError("预选与版本状态不一致")
    if read(directory/(day+".json"))!=view:
        raise ValueError("归档与最新快照不一致")
    for name in (day,"latest"):
        if (directory/(name+".md")).read_text(encoding="utf8")!=report.render(view):
            raise ValueError("Markdown 与预选不一致")
    if (root/"README.md").read_text(encoding="utf8")!=home(root,report.render(view,home=True)):
        raise ValueError("首页未同步")
    print(day,view["next_session"],"versions",len(view["strategies"]),"conditions",len(view["opening_plan"]))


def main():
    from exchange_calendars import get_calendar
    parser = argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args()
    cal = get_calendar("XSHG")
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
