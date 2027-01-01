#!/usr/bin/env python3
"""Nästa sophämtning för Tazettvägen 8 från nykoping.se."""

from __future__ import annotations

import argparse
import html as htmlmod
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ADRESS = "Tazettvägen 8"
PAGE_URL = (
    "https://www.nykoping.se/bo-bygga--miljo/avfall--atervinning"
    "/sok-din-hamtningsdag/?adress=Tazettv%C3%A4gen%208"
)
API_URL = (
    "https://www.nykoping.se/api/sophamtning/resultat"
    "?adress=Tazettv%C3%A4gen%208"
    "&block=a4cb787e-f9e3-45a3-ab99-58d72f8cd1d8"
)
USER_AGENT = "HomeAssistant-Tazettvagen"
ICS_PATH = Path("/config/www/sophamtning.ics")
ICS_FEED_URL = "https://gist.githubusercontent.com/josefnorlin/207c128abafab73d7b963914ac2ca963/raw/sophamtning.ics"
GIST_ID = "207c128abafab73d7b963914ac2ca963"
INTERVAL_DAYS = {"1": 28, "2": 14}
ICS_HORIZON_DAYS = 400
CRLF = "\r\n"

INNEHALL = {
    "1": {
        "karl": "Kärl 1",
        "innehall": "Restavfall, plast, tidningar, ofärgat glas",
        "innehall_kort": "rest, plast, tidningar, ofärgat glas",
    },
    "2": {
        "karl": "Kärl 2",
        "innehall": "Matavfall, papper, färgat glas, metall",
        "innehall_kort": "matavfall, papper, färgat glas, metall",
    },
}

POST_RE = re.compile(
    r'<li class="soph__post">\s*'
    r'<h4 class="soph__avfall">(?P<typ>[^<]+)</h4>'
    r'(?P<body>.*?)</li>',
    re.S,
)
TIME_RE = re.compile(
    r'<time datetime="(?P<datum>[0-9]{4}-[0-9]{2}-[0-9]{2})">(?P<text>[^<]*)</time>'
)
KARL_RE = re.compile(r"<dd>(?P<karl>[^<]+)</dd>")
ADRESS_RE = re.compile(r'class="soph__rubrik"[^>]*>(?P<adress>[^<]+)</h3>')
TYP_NUM_RE = re.compile(r"(\d+)")


def _innehall(typ: str) -> dict[str, str]:
    m = TYP_NUM_RE.search(typ or "")
    return INNEHALL.get(m.group(1) if m else "", {})


def parse(html: str) -> dict:
    text = htmlmod.unescape(html)
    addr_m = ADRESS_RE.search(text)
    hamtningar: list[dict] = []
    for post in POST_RE.finditer(text):
        typ = " ".join(post.group("typ").split())
        body = post.group("body")
        time_m = TIME_RE.search(body)
        karl_m = KARL_RE.search(body)
        extra = _innehall(typ)
        item = {
            "typ": typ,
            "karl": extra.get("karl") or typ,
            "datum": time_m.group("datum") if time_m else "",
            "datum_text": " ".join((time_m.group("text") if time_m else "").split()),
            "behallare": " ".join((karl_m.group("karl") if karl_m else "").split()),
            "innehall": extra.get("innehall") or typ,
            "innehall_kort": extra.get("innehall_kort") or typ,
        }
        hamtningar.append(item)
    return {
        "adress": " ".join((addr_m.group("adress") if addr_m else ADRESS).split()),
        "hamtningar": hamtningar,
        "kalla": PAGE_URL,
    }


def pick_next(payload: dict, today: date) -> dict:
    today_s = today.isoformat()
    upcoming = [h for h in payload.get("hamtningar") or [] if h.get("datum") and h["datum"] >= today_s]
    upcoming.sort(key=lambda h: (h["datum"], h.get("typ") or ""))
    if not upcoming:
        return {
            **payload,
            "nasta_typ": "",
            "nasta_karl": "",
            "nasta_datum": "",
            "nasta_text": "",
            "nasta_innehall": "",
            "nasta_innehall_kort": "",
        }
    first = upcoming[0]
    same = [h for h in upcoming if h["datum"] == first["datum"]]
    return {
        **payload,
        "nasta_typ": " + ".join(h["typ"] for h in same),
        "nasta_karl": " + ".join(h["karl"] for h in same),
        "nasta_datum": first["datum"],
        "nasta_text": first["datum_text"],
        "nasta_innehall": " · ".join(h["innehall"] for h in same),
        "nasta_innehall_kort": " · ".join(h["innehall_kort"] for h in same),
    }


def fetch(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _typ_num(typ: str) -> str:
    m = TYP_NUM_RE.search(typ or "")
    return m.group(1) if m else ""


def expand_events(payload: dict, today: date, horizon_days: int = ICS_HORIZON_DAYS) -> list[dict]:
    """Official next date per kärl, then the 2-/4-week cadence out to horizon."""
    end = today + timedelta(days=horizon_days)
    events: list[dict] = []
    for h in payload.get("hamtningar") or []:
        if not h.get("datum"):
            continue
        step = INTERVAL_DAYS.get(_typ_num(h["typ"]), 14)
        d = date.fromisoformat(h["datum"])
        n = 0
        while d <= end:
            if d >= today:
                events.append({**h, "datum": d.isoformat(), "seq": n, "beraknad": n > 0})
            n += 1
            d += timedelta(days=step)
    events.sort(key=lambda e: (e["datum"], e.get("typ") or ""))
    return events


def _ics_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _ics_fold(line: str) -> str:
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts = []
    while raw:
        chunk, raw = raw[:75], raw[75:]
        parts.append(chunk.decode("utf-8"))
        if raw:
            raw = b" " + raw
    return CRLF.join(parts)


def to_ics(payload: dict, today: date | None = None, now: datetime | None = None) -> str:
    today = today or date.today()
    events = expand_events(payload, today)
    if now is not None:
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    elif events:
        stamp = max(e["datum"] for e in events).replace("-", "") + "T000000Z"
    else:
        stamp = today.isoformat().replace("-", "") + "T000000Z"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Tazettvägen//Sophämtning//SV",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Sophämtning Tazettvägen 8",
        "X-WR-TIMEZONE:Europe/Stockholm",
        "X-WR-CALDESC:Kärl 1 var 4:e vecka · Kärl 2 varannan vecka. Ställ ut kvällen innan.",
    ]
    for ev in events:
        day = ev["datum"].replace("-", "")
        nxt = (date.fromisoformat(ev["datum"]) + timedelta(days=1)).strftime("%Y%m%d")
        num = _typ_num(ev["typ"]) or "x"
        uid = f"sophamtning-karl{num}-n{ev['seq']}@tazettvagen8"
        summary = f"Sophämtning · {ev['karl']}"
        desc = (
            f"{ev['innehall']}. Ställ ut kvällen innan. "
            f"Hämtning från 05:00. {payload.get('adress') or ADRESS}."
        )
        if ev.get("beraknad"):
            desc += " Beräknad från kommunens intervall; helgflyttar kan ändra dagen."
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{day}",
                f"DTEND;VALUE=DATE:{nxt}",
                _ics_fold(f"SUMMARY:{_ics_escape(summary)}"),
                _ics_fold(f"DESCRIPTION:{_ics_escape(desc)}"),
                f"LOCATION:{_ics_escape(payload.get('adress') or ADRESS)}",
                "TRANSP:TRANSPARENT",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                _ics_fold(f"DESCRIPTION:{_ics_escape('Ställ ut ' + ev['karl'] + ' ikväll')}"),
                "TRIGGER:-PT15H",
                "END:VALARM",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return CRLF.join(lines) + CRLF


def write_ics(path: str | Path, payload: dict | None = None, today: date | None = None) -> Path:
    payload = payload if payload is not None else load(today)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_ics(payload, today=today), encoding="utf-8")
    return out


def load(today: date | None = None) -> dict:
    today = today or date.today()
    try:
        html = fetch(API_URL)
    except (urllib.error.URLError, TimeoutError, OSError):
        html = fetch(PAGE_URL)
    parsed = parse(html)
    if not parsed["hamtningar"]:
        parsed = parse(fetch(PAGE_URL))
    return pick_next(parsed, today)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sophämtning Tazettvägen 8")
    parser.add_argument("--ics", metavar="PATH", help="skriv iCal-fil (Gmail-prenumeration)")
    parser.add_argument("--json", action="store_true", help="skriv JSON till stdout")
    args = parser.parse_args(argv)
    try:
        payload = load()
    except Exception as exc:  # noqa: BLE001 — command_line needs a clear stderr
        print(f"sophamtning failed: {exc}", file=sys.stderr)
        return 1
    if args.ics:
        write_ics(args.ics, payload)
    if args.json or not args.ics:
        json.dump(payload, sys.stdout, ensure_ascii=False, separators=(",", ":"))
        sys.stdout.write("\n")
    return 0 if payload.get("nasta_datum") else 2


if __name__ == "__main__":
    raise SystemExit(main())
