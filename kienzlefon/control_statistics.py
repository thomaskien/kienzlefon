"""Daily Berlin ingress counts. Read access never increments a counter."""
from datetime import datetime, timedelta
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

from .telephony_control import UUID

ZONE = ZoneInfo("Europe/Berlin")
ROUTES = {"ivr": "Sprachmenü", "ai": "AI", "queue": "Warteschlange", "prescription": "Rezept",
          "referral": "Überweisung", "appointment": "Termin", "callback": "Rückrufwunsch",
          "other": "Sonstiges", "opening_hours": "Öffnungszeiten", "pharmacy": "Apotheke",
          "specialist": "Fachstelle"}


class Statistics:
    def __init__(self, journal, pbx_id):
        self.journal, self.pbx = journal, pbx_id
        self.last = self.session = None
        self.failure = False
        with journal.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ingress(pbx TEXT, uid TEXT, entered INTEGER, PRIMARY KEY(pbx,uid));
                CREATE INDEX IF NOT EXISTS ingress_time ON ingress(pbx,entered);
                CREATE TABLE IF NOT EXISTS paths(pbx TEXT, uid TEXT, route TEXT, PRIMARY KEY(pbx,uid,route));
                CREATE TABLE IF NOT EXISTS coverage(pbx TEXT, day TEXT, first REAL, last REAL, gap INTEGER,
                                                     PRIMARY KEY(pbx,day));
            """)

    def capture(self, events, session, gap=False):
        now = time.time()
        rows = [r for r in events if r.get("event", "").lower() == "userevent"
                and r.get("userevent") in {"KienzlefonCallEntered", "KienzlefonCallRoute"}
                and r.get("schemaversion") == "1" and r.get("pbxid") == self.pbx]
        if not rows and not gap and self.session == session and self.last and 0 <= now - self.last < 3:
            return
        day = datetime.fromtimestamp(now, ZONE).date().isoformat()
        try:
            with self.journal.connect() as db:
                previous = db.execute("SELECT day,last FROM coverage WHERE pbx=? ORDER BY last DESC LIMIT 1",
                                      (self.pbx,)).fetchone()
                gap |= self.failure or bool(previous and (self.session != session or now - previous[1] > 10))
                start = now if gap or not previous else previous[1]
                for row in rows:
                    uid, raw = row.get("callid", "").lower(), row.get("enteredat", "")
                    route = row.get("route", "") if row["userevent"] == "KienzlefonCallRoute" else None
                    if (not UUID.fullmatch(uid) or not re.fullmatch("[0-9]{9,11}", raw)
                            or not 946684800 <= int(raw) <= now + 5 or route is not None and route not in ROUTES):
                        continue
                    db.execute("INSERT OR IGNORE INTO ingress VALUES(?,?,?)", (self.pbx, uid, int(raw)))
                    if db.execute("SELECT entered FROM ingress WHERE pbx=? AND uid=?",
                                  (self.pbx, uid)).fetchone()[0] != int(raw):
                        gap = True
                    elif route:
                        db.execute("INSERT OR IGNORE INTO paths VALUES(?,?,?)", (self.pbx, uid, route))
                db.execute("""INSERT INTO coverage VALUES(?,?,?,?,?) ON CONFLICT(pbx,day) DO UPDATE SET
                              last=MAX(last,excluded.last),gap=MAX(gap,excluded.gap)""",
                           (self.pbx, day, start, now, int(gap)))
                if not previous or previous[0] != day:
                    db.execute("DELETE FROM ingress WHERE pbx=? AND entered<?", (self.pbx, int(now - 3 * 86400)))
                    db.execute("DELETE FROM paths WHERE pbx=? AND uid NOT IN (SELECT uid FROM ingress WHERE pbx=?)",
                               (self.pbx, self.pbx))
                    db.execute("DELETE FROM coverage WHERE pbx=? AND last<?", (self.pbx, now - 3 * 86400))
            self.last, self.session, self.failure = now, session, False
        except sqlite3.Error:
            self.failure = True

    def today(self, online):
        now = time.time()
        start = datetime.fromtimestamp(now, ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        day = start.date().isoformat()
        data = dict(date=day, timezone=ZONE.key, period_start=start.isoformat(), period_end=end.isoformat(),
                    incoming_calls=None, status="unavailable", as_of=None, reason_code="storage_unavailable",
                    routes=None, unclassified_calls=None)
        if self.failure:
            return data
        args = (self.pbx, int(start.timestamp()), int(end.timestamp()))
        where = " WHERE i.pbx=? AND i.entered>=? AND i.entered<?"
        try:
            with self.journal.connect() as db:
                db.execute("BEGIN")
                coverage = db.execute("SELECT first,last,gap FROM coverage WHERE pbx=? AND day=?",
                                      (self.pbx, day)).fetchone()
                if not coverage:
                    return dict(data, reason_code="not_configured")
                counts = dict(db.execute("SELECT route,count(*) FROM ingress i JOIN paths USING(pbx,uid)"
                                         + where + " GROUP BY route", args))
                total, unclassified = db.execute("SELECT count(*),count(*)-count(route) FROM ingress i LEFT JOIN "
                    "(SELECT pbx,uid,min(route) AS route FROM paths GROUP BY pbx,uid) USING(pbx,uid)"
                    + where, args).fetchone()
        except sqlite3.Error:
            return data
        first, last, gap = coverage
        reason = ("capture_gap" if gap or not online or now - last > 10 else
                  "initial_partial_day" if first > start.timestamp() else None)
        return dict(data, status="partial" if reason else "complete", reason_code=reason,
                    incoming_calls=total, unclassified_calls=unclassified,
                    as_of=datetime.fromtimestamp(last, ZONE).replace(microsecond=0).isoformat(),
                    routes=[dict(id=k, label=v, incoming_calls=counts.get(k, 0)) for k, v in ROUTES.items()])

