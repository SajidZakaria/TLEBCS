"""Read-only YAGPDB integration and durable staff-operated payout requests."""
import asyncio
import json
import re
import sqlite3
import time

import aiohttp
from discord.ext import commands


class Unavailable(commands.UserInputError):
    def __init__(self):
        super().__init__("Fresh reputation data is unavailable. Try again later.")


class Leaderboard:
    def __init__(self, guild_id):
        self.url = f"https://yagpdb.xyz/api/{guild_id}/reputation/leaderboard"
        self.lock = asyncio.Lock()
        self.next_read = 0

    async def _page(self, session, offset):
        async with session.get(self.url, params={"limit": 100, "offset": offset},
                               headers={"Cache-Control": "no-cache"}) as response:
            if response.status == 429:
                delay = response.headers.get("Retry-After", "300")
                self.next_read = time.monotonic() + 300
                if delay.isdigit():
                    self.next_read = time.monotonic() + max(300, int(delay))
            response.raise_for_status()
            if response.status != 200 or int(response.headers.get("Age", 0)) > 0:
                raise Unavailable()
            return await response.json()

    async def read(self):
        # Never return the previous run on error. Bound even a broken infinite feed.
        async with self.lock:
            if time.monotonic() < self.next_read:
                raise Unavailable()
            self.next_read = time.monotonic() + 30
            try:
                async with asyncio.timeout(180), aiohttp.ClientSession(
                        timeout=aiohttp.ClientTimeout(total=15)) as session:
                    return await self._collect(session)
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                raise Unavailable() from exc
            finally:
                self.next_read = max(self.next_read, time.monotonic() + 30)

    async def _collect(self, session):
        result = {}
        last = None
        rank = 0
        for offset in range(0, 10000, 100):
            if offset:
                await asyncio.sleep(1)
            page = await self._page(session, offset)
            if not isinstance(page, list) or len(page) > 100:
                raise Unavailable()
            for row in page:
                uid, points = row["user_id"], row["points"]
                if not re.fullmatch(r"[1-9][0-9]{0,19}", str(uid)) or type(points) is not int:
                    raise Unavailable()
                uid = int(uid)
                if uid in result or (last is not None and points > last):
                    raise Unavailable()
                if points != last:
                    rank = len(result) + 1
                if row["rank"] != rank or not isinstance(row["username"], str):
                    raise Unavailable()
                result[uid] = {"points": points, "username": row["username"]}
                last = points
            if len(page) < 100:
                if not result:
                    raise Unavailable()
                return result
        raise Unavailable()


def check_balance(rows, uid, amount):
    if uid not in rows:
        raise commands.BadArgument("No leaderboard entry. Verify the balance in YAGPDB.")
    points = rows[uid]["points"]
    if amount < 0 and points + amount < 0:
        raise commands.BadArgument(f"Insufficient balance ({points} Bytecoins).")
    return points


class Requests:
    """One database per guild. No balance or automated write authority."""
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS payouts (
                id INTEGER PRIMARY KEY, reference TEXT UNIQUE NOT NULL,
                requester TEXT NOT NULL, title TEXT NOT NULL, awards TEXT NOT NULL,
                standings TEXT NOT NULL,
                operator TEXT, status TEXT NOT NULL DEFAULT 'pending',
                created TEXT DEFAULT CURRENT_TIMESTAMP, closed TEXT
            );
            CREATE TABLE IF NOT EXISTS claimed (
                recipient TEXT PRIMARY KEY, payout INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payout_reopens (
                id INTEGER PRIMARY KEY, payout INTEGER NOT NULL,
                cancelled_by TEXT NOT NULL, cancelled_at TEXT NOT NULL,
                reopened_by TEXT NOT NULL, reopened_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)

    def get(self, number):
        row = self.db.execute("SELECT * FROM payouts WHERE id=?", (number,)).fetchone()
        if not row:
            raise commands.BadArgument("Unknown request.")
        return row

    def find(self, reference):
        return self.db.execute("SELECT * FROM payouts WHERE reference=?", (reference,)).fetchone()

    def submit(self, reference, requester, title, awards, standings=None):
        if not awards or len({uid for uid, _ in awards}) != len(awards):
            raise commands.BadArgument("Choose distinct recipients.")
        if any(not 0 < abs(delta) <= 100 for _, delta in awards):
            raise commands.BadArgument("Each nonzero adjustment must be within ±100.")
        with self.db:
            inserted = self.db.execute(
                "INSERT OR IGNORE INTO payouts(reference,requester,title,awards,standings) VALUES (?,?,?,?,?)",
                (reference, str(requester), title, json.dumps(awards), json.dumps(standings or {}))).rowcount
            row = self.find(reference)
            if row["awards"] != json.dumps(awards):
                raise commands.BadArgument("Reference already used with different awards. Review pending requests.")
            return row, bool(inserted)

    def pending(self, after):
        return self.db.execute(
            "SELECT * FROM payouts WHERE closed IS NULL AND id > ? ORDER BY id LIMIT 8",
            (after,)).fetchall()

    def claim(self, number, operator):
        try:
            with self.db:
                if not self.db.execute(
                    "UPDATE payouts SET operator=?,status='claimed' WHERE id=? AND status='pending'",
                    (str(operator), number)).rowcount:
                    raise commands.BadArgument("Already claimed or closed. Do not pay again.")
                row = self.get(number)
                self.db.executemany("INSERT INTO claimed VALUES (?,?)",
                                    ((str(uid), number) for uid, _ in json.loads(row["awards"])))
                return row
        except sqlite3.IntegrityError as exc:
            raise commands.BadArgument("Another claim involves this recipient. Reconcile it first.") from exc

    def settle(self, number, operator, paid):
        with self.db:
            if not self.db.execute(
                """UPDATE payouts SET status=?, closed=CURRENT_TIMESTAMP
                   WHERE id=? AND operator=? AND status='claimed'""",
                ("paid" if paid else "cancelled", number, str(operator))).rowcount:
                raise commands.BadArgument("Only the current claimant can close an open claim.")
            self.db.execute("DELETE FROM claimed WHERE payout=?", (number,))
            return self.get(number)

    def reopen(self, number, operator):
        # Archive each cancellation and reopen the same reference atomically.
        # The conditional INSERT takes the write lock before we reset the row.
        with self.db:
            archived = self.db.execute(
                """INSERT INTO payout_reopens(payout, cancelled_by, cancelled_at, reopened_by)
                   SELECT id, operator, closed, ? FROM payouts
                   WHERE id=? AND status='cancelled'""", (str(operator), number))
            if archived.rowcount != 1:
                raise commands.BadArgument("Only a cancelled, completely unpaid request can be reopened.")
            self.db.execute(
                "UPDATE payouts SET status='pending', operator=NULL, closed=NULL WHERE id=?",
                (number,))
            return self.get(number)
