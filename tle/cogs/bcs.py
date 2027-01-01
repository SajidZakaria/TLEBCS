from os import environ


import io
import html
import time
import math
import json
import logging
import functools
import re
from pathlib import Path
from tle import constants
from tle.util import discord_common, codeforces_api as cf
from tle.util.reputation import Leaderboard, Requests, check_balance
from tle.cogs.top_users import update_channels
import asyncio
import discord
import datetime


from mee6_py_api import API
from discord.ext import commands, tasks

from tle.util.bcs_tools import vjudge_scraper
from tle.util import codeforces_common as cf_common
from tle.constants import TLE_ADMIN, TLE_MODERATOR, ALLOWED_ROLES

from tle.util.db import xp_db, vjudge_db, league_db

GUILD_ID = int(environ.get("GUILD_ID"))
GIFT_ROLE = environ.get("GIFT_ROLE", "Gifter")
MOD_CHANNEL_ID = int(environ.get("MOD_CHANNEL_ID"))
BYTECOIN_CHANNEL_ID = int(environ.get("BYTECOIN_CHANNEL_ID"))
BCS_PRIZES_CHANNEL_ID = int(
    environ.get(
        "BCS_PRIZES_CHANNEL_ID",
    )
)
TOTAL_BYTECOINS_CHANNEL_ID = int(environ.get("TOTAL_BYTECOINS_CHANNEL_ID", 0))
BYTECOIN_VALUE_CHANNEL_ID = int(environ.get("BYTECOIN_VALUE_CHANNEL_ID", 0))
LEAGUE_SEASON_CHANNEL_ID = int(environ.get("LEAGUE_SEASON_CHANNEL_ID", 0))

logger = logging.getLogger(__name__)


def safe_job(func):
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            await func(*args, **kwargs)
        except Exception as exc:
            logger.error("%s failed (%s). Will retry next cycle.", func.__name__, type(exc).__name__)
    return wrapper


def rating_to_color(rating):
    """returns (r, g, b) pixels values corresponding to rating"""
    # TODO: Integrate these colors with the ranks in codeforces_api.py
    BLACK = (10, 10, 10)
    RED = (255, 20, 20)
    BLUE = (0, 0, 200)
    GREEN = (0, 140, 0)
    ORANGE = (250, 140, 30)
    PURPLE = (160, 0, 120)
    CYAN = (0, 165, 170)
    GREY = (70, 70, 70)
    if rating is None or rating == "N/A":
        return BLACK
    if rating < 1200:
        return GREY
    if rating < 1400:
        return GREEN
    if rating < 1600:
        return CYAN
    if rating < 1900:
        return BLUE
    if rating < 2100:
        return PURPLE
    if rating < 2400:
        return ORANGE
    return RED


def get_leaderboard_image(rankings):
    """return PIL image for rankings"""
    SMOKE_WHITE = (250, 250, 250)
    BLACK = (0, 0, 0)

    DISCORD_GRAY = (0.212, 0.244, 0.247)

    ROW_COLORS = ((0.95, 0.95, 0.95), (0.9, 0.9, 0.9))

    WIDTH = 900
    HEIGHT = 800
    BORDER_MARGIN = 20
    COLUMN_MARGIN = 10
    HEADER_SPACING = 1.25
    WIDTH_RANK = 0.08 * WIDTH
    WIDTH_NAME = 0.42 * WIDTH
    WIDTH_UNIVERSITY = 0.25 * WIDTH
    LINE_HEIGHT = (HEIGHT - 2 * BORDER_MARGIN) / (15 + HEADER_SPACING)

    from tle.util.rendering import cairo, Pango, PangoCairo
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    context = cairo.Context(surface)
    context.set_line_width(1)
    context.set_source_rgb(*DISCORD_GRAY)
    context.rectangle(0, 0, WIDTH, HEIGHT)
    context.fill()
    layout = PangoCairo.create_layout(context)
    layout.set_font_description(
        Pango.font_description_from_string(",".join(FONTS) + " 20")
    )
    layout.set_ellipsize(Pango.EllipsizeMode.END)

    def draw_bg(y, color_index):
        nxty = y + LINE_HEIGHT

        # Simple
        context.move_to(BORDER_MARGIN, y)
        context.line_to(WIDTH, y)
        context.line_to(WIDTH, nxty)
        context.line_to(0, nxty)
        context.set_source_rgb(*ROW_COLORS[color_index])
        context.fill()

    def draw_row(pos, username, uni, rating, color, y, bold=False):
        context.set_source_rgb(*[x / 255.0 for x in color])

        if uni is None:
            uni = "N/A"
        context.move_to(BORDER_MARGIN, y)

        def draw(text, width=-1):
            text = html.escape(text)
            if bold:
                text = f"<b>{text}</b>"
            layout.set_width((width - COLUMN_MARGIN) * 1000)  # pixel = 1000 pango units
            layout.set_markup(text, -1)
            PangoCairo.show_layout(context, layout)
            context.rel_move_to(width, 0)

        draw(pos, WIDTH_RANK)
        draw(username, WIDTH_NAME)
        draw(uni, WIDTH_UNIVERSITY)
        draw(rating)

    #

    y = BORDER_MARGIN

    # draw header
    draw_row("#", "Name", "University", "Points", SMOKE_WHITE, y, bold=True)
    y += LINE_HEIGHT * HEADER_SPACING

    rankings = rankings[:15]
    for i, (pos, name, uni, rating, score) in enumerate(rankings):
        color = rating_to_color(rating)
        draw_bg(y, i % 2)
        draw_row(
            str(pos),
            f'{name} ({rating if rating else "N/A"})',
            uni,
            str(score),
            color,
            y,
        )
        if rating and rating >= 3000:  # nutella
            draw_row("", name[0], uni[0], "", BLACK, y)
        y += LINE_HEIGHT

    image_data = io.BytesIO()
    surface.write_to_png(image_data)
    image_data.seek(0)
    discord_file = discord.File(image_data, filename="leaderboard.png")
    return discord_file


FONTS = [
    "Noto Sans",
    "Noto Sans CJK JP",
    "Noto Sans CJK SC",
    "Noto Sans CJK TC",
    "Noto Sans CJK HK",
    "Noto Sans CJK KR",
]


class BCS(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.board = Leaderboard(GUILD_ID)
        self.requests = Requests(Path(constants.DB_DIR) / f"payouts-{GUILD_ID}.db")
        self.contest_lock = asyncio.Lock()
        self.season_lock = asyncio.Lock()
        self.last_backup = None
        self.last_tvl = -1800
        self.last_role = {}

    @commands.Cog.listener()
    async def on_ready(self):
        if self.bot.get_guild(GUILD_ID):
            for loop in (self.reconcile_coins, self.update_xp_roles, self.populate_contestants):
                if not loop.is_running():
                    loop.start()

    def cog_unload(self):
        for loop in (self.reconcile_coins, self.update_xp_roles, self.populate_contestants):
            loop.cancel()
        self.requests.db.close()

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        tracked = set(ALLOWED_ROLES) | {rank.title for rank in cf.RATED_RANKS}
        if [r.id for r in before.roles if r.name in tracked] != [r.id for r in after.roles if r.name in tracked]:
            await self.single_user_update(after)

    @commands.Cog.listener()
    async def on_user_update(self, before, after):
        guild = self.bot.get_guild(GUILD_ID)
        if guild and before.name != after.name:
            member = await discord_common.lookup_member(guild, after.id)
            if member:
                await self.single_user_update(member)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        await self.single_user_update(member)

    @commands.hybrid_group(brief="BCS commands", invoke_without_command=True)
    async def bcs(self, ctx):
        await ctx.send_help(ctx.command)

    @bcs.command(brief="Say hello")
    async def hello(self, ctx):
        await ctx.send(f"**Hi {ctx.author.mention}**")

    @bcs.command(brief="Show Codeforces standings")
    async def ranklist(self, ctx, contest_id: int):
        await self.bot.get_command("ranklist")(ctx, contest_id)

    async def request_awards(self, reference, requester, title, awards, standings=None):
        row, created = self.requests.submit(reference, requester, title, awards, standings)
        if created:
            channel = self.bot.get_channel(MOD_CHANNEL_ID)
            if channel:
                try:
                    await channel.send(f"Bytecoin request #{row['id']} ({reference}) pending. "
                                       "Review /bcs pending before claiming.")
                except discord.HTTPException:
                    logger.warning("Could not notify staff of a pending request")
        return f"Request #{row['id']} is {row['status']}. No automatic payment."

    @bcs.command(brief="Record the contest and request prizes for its top 3 or 5 members")
    @commands.has_role("Bot Mod")
    async def contest_update(self, ctx, contest_id: int, *, contest_name: str):
        if ctx.guild.id != GUILD_ID:
            return
        message = await self.record_contest(ctx, contest_id, contest_name, prizes=True)
        await ctx.send(message, ephemeral=True)

    @bcs.command(brief="Record a contest without requesting prizes")
    @commands.has_role("Bot Mod")
    async def contest_update2(self, ctx, contest_id: int, *, contest_name: str):
        await ctx.send(await self.record_contest(ctx, contest_id, contest_name, prizes=False))

    async def record_contest(self, ctx, contest_id, contest_name, *, prizes):
        async with self.contest_lock:
            reference = f"cf:{contest_id}"
            previous = self.requests.find(reference)
            if prizes and previous:
                return f"Existing request #{previous['id']} is {previous['status']}. No new payout."
            contest, _, rows = await cf.contest.standings(contest_id=contest_id)
            if contest.phase != "FINISHED" or not rows:
                raise commands.BadArgument("No final standings available.")
            handles = {h.casefold(): uid for uid, h in cf_common.user_db.get_handles_for_guild(GUILD_ID)}
            ranks, eligible, handles_by_user = {}, [], {}
            position = 0
            for row in rows:
                party = row.party
                if party.ghost or party.participantType not in ("CONTESTANT", "OUT_OF_COMPETITION"):
                    continue
                position += 1
                handle = party.members[0].handle
                uid = handles.get(handle.casefold())
                if uid is None or uid in ranks:
                    continue
                if await discord_common.lookup_member(ctx.guild, uid) is None:
                    continue
                ranks[uid] = position
                if party.participantType == "CONTESTANT":
                    eligible.append(uid)
                    handles_by_user[uid] = handle
            if not ranks:
                raise commands.BadArgument("No eligible linked contestants. Check registrations.")
            await self.cf_update(list(ranks), ranks, contest_id, contest_name)
            if not prizes or not eligible:
                return "League updated without prizes."
            name = contest_name.lower()
            five = "global" in name or ("div. 1" in name and "div. 2" in name)
            amounts = [35, 30, 25, 20, 15] if five else [30, 25, 20]
            awards = list(zip(eligible, amounts))
            standings = {uid: f"{handles_by_user[uid]} ({ranks[uid]})" for uid, _ in awards}
            return await self.request_awards(reference, ctx.author.id,
                f"Top {len(amounts)} - {contest_name} - {contest_id}", awards, standings)

    async def _get_user_bytecoins(self, member):
        return check_balance(await self.board.read(), member.id, 0)

    @bcs.command(brief="Check a fresh YAGPDB balance")
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def balance(self, ctx, member: discord.Member = None):
        member = member or ctx.author
        await ctx.send(f"{member.mention} has {await self._get_user_bytecoins(member)} Bytecoins.")

    async def manual(self, ctx, reference, awards):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", reference):
            raise commands.BadArgument("Use a stable event ID (letters, numbers, hyphens or underscores).")
        key = "manual:" + reference.lower()
        if any(not 0 < abs(delta) <= 100 for _, delta in awards):
            raise commands.BadArgument("Each nonzero adjustment must be within ±100.")
        if not self.requests.find(key) and any(delta < 0 for _, delta in awards):
            rows = await self.board.read()
            for uid, delta in awards:
                if delta < 0:
                    check_balance(rows, uid, delta)
        await ctx.send(await self.request_awards(key, ctx.author.id, key, awards), ephemeral=True)

    @bcs.command(brief="Request a signed adjustment. Reuse the same reference on retries")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR, GIFT_ROLE)
    async def gift(self, ctx, member: discord.Member, amount: int, reference: str):
        await self.manual(ctx, reference, [(member.id, amount)])

    @bcs.command(brief="Split a collaborative prize with 40, 35 and 30 caps")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR, GIFT_ROLE)
    async def giftcc(self, ctx, reference: str, amount: int, first: discord.Member,
                     second: discord.Member = None, third: discord.Member = None):
        if amount <= 0:
            raise commands.BadArgument("A collaborative prize must be positive.")
        entrants = [(m, cap) for m, cap in zip((first, second, third), (40, 35, 30)) if m]
        await self.manual(ctx, reference, [(m.id, min(cap, amount // len(entrants)))
                                          for m, cap in entrants])

    @bcs.command(brief="Request 25, 20 and 15 Bytecoins for SSC winners")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR, GIFT_ROLE)
    async def giftssc(self, ctx, reference: str, first: discord.Member,
                      second: discord.Member = None, third: discord.Member = None):
        await self.manual(ctx, reference, [(m.id, amount) for m, amount in
                          zip((first, second, third), (25, 20, 15)) if m])

    @bcs.command(brief="List unpaid requests after an optional request number")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    async def pending(self, ctx, after: int = 0):
        lines = []
        for row in self.requests.pending(after):
            changes = ", ".join(f"{uid} {delta:+}" for uid, delta in json.loads(row["awards"]))
            lines.append(f"#{row['id']} {row['reference']} by {row['requester']} "
                         f"{row['status']} {row['operator'] or ''}\n{changes}")
        await ctx.send("\n".join(lines) or "No outstanding requests.", ephemeral=True)

    @bcs.command(brief="Take exclusive responsibility for a manual YAGPDB payout")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    async def claim(self, ctx, number: int):
        row = self.requests.claim(number, ctx.author.id)
        instructions = ["Check live balances and YAGPDB logs first. Never overdraw or repeat an adjustment.",
                        "Use YAGPDB as authorized staff, then /bcs settle after verification."]
        for uid, delta in json.loads(row["awards"]):
            action = "give" if delta > 0 else "take"
            instructions.append(f"YAGPDB /rep {action} · user {uid} · amount {abs(delta)}")
        await ctx.send("\n".join(instructions), ephemeral=True)

    @bcs.command(brief="Attest that all payments were verified, or cancel a completely unpaid claim")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    async def settle(self, ctx, number: int, paid: bool):
        row = self.requests.settle(number, ctx.author.id, paid)
        await ctx.send(f"Recorded #{number} as {row['status']} by staff attestation.", ephemeral=True)
        if paid and row["reference"].startswith(("cf:", "xp:")):
            standings = json.loads(row["standings"])
            details = "\n".join(f"{i}. {standings.get(str(uid), '')} <@{uid}> **{delta:+} Bytecoins**"
                                for i, (uid, delta) in enumerate(json.loads(row["awards"]), 1))
            await self.bot.get_channel(BCS_PRIZES_CHANNEL_ID).send(
                embed=discord.Embed(title=row["title"][:256], description=details, color=0x00FF00))

    @bcs.command(brief="Reopen a cancelled request after checking every recipient in YAGPDB")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    @discord.app_commands.describe(confirmed_unpaid="Confirm the logs show no adjustment for any recipient")
    async def reopen(self, ctx, number: int, confirmed_unpaid: bool):
        if not confirmed_unpaid:
            raise commands.BadArgument("Verify that the entire request is unpaid before reopening.")
        row = self.requests.reopen(number, ctx.author.id)
        await ctx.send(f"Request #{number} ({row['reference']}) is pending again. "
                       "Review /bcs pending and claim it before paying.", ephemeral=True)

    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR, "Contest Manager")
    @bcs.command(brief="add vjudge ssc ranklist to league")
    async def update_ssc_result(self, ctx, contest_id: int, *, exclude: str = ""):
        if ctx.guild.id != GUILD_ID:
            return
        result, contest_name = await vjudge_scraper(contest_id)
        contest_url = f"https://vjudge.net/contest/{contest_id}"

        try:
            excluded = [x.strip() for x in exclude.split(",")]
        except:
            await ctx.send(
                "Invalid excluded list. Use `/bcs update_ssc_result <contest_id> user_name1, user_name2, ...`"
            )
            return

        excluded = [x for x in excluded if x != ""]
        good_participants = []
        excluded_count = 0
        for user in result:
            if result[user]["username"] in excluded:
                excluded_count += 1
            else:
                good_participants.append(result[user])

        result = good_participants
        for i, user in enumerate(result):
            user["rank"] = i + 1

        arank = 0
        batch = []
        for user in result:
            user_id = await vjudge_db.get_id_from_vjudge_handle(user["username"])

            if user_id == None:
                continue

            arank += 1
            add = math.ceil(1000.0 / (arank + 4))
            batch.append((user_id, user["rank"], add))
        async with self.contest_lock:
            await league_db.replace_contest(contest_id, "VJudge", contest_name, contest_url, batch)

        title = f"UPDATED - SSC - {contest_id}"
        description = f"**Total valid participants:** {len(result)}\n"
        description += f"**Total excluded participants:** {excluded_count}\n"
        description += f"**Updated for:** {arank} participants\n"

        await ctx.send(
            embed=discord.Embed(title=title, description=description, color=0x00FF00)
        )

    @commands.hybrid_group(brief="Vjudge commands", invoke_without_command=True)
    async def vjudge(self, ctx):
        await ctx.send_help(ctx.command)

    @vjudge.command(brief="identify vjudge handle")
    async def identify(self, ctx, handle: str):
        if ctx.guild.id != GUILD_ID:
            return
        user = await vjudge_db.get_vjudge_user(ctx.author.id)
        if user is not None:
            await ctx.send(
                f"**Your vjudge handle is already set to `{user[1]}`**\nContact Admin to change your handle"
            )
            return

        other_user = await vjudge_db.get_id_from_vjudge_handle(handle)
        if other_user is not None:
            await ctx.send(
                f"**The handle `{handle}` is already taken by {self.bot.get_user(other_user) or other_user}**"
            )
            return

        await vjudge_db.add_vjudge_user(ctx.author.id, handle)
        await ctx.send(
            f"**{ctx.author.mention} your vjudge handle has been set to `{handle}`**"
        )
        await self.single_user_update(ctx.author)

    @vjudge.command(brief="get vjudge handle")
    async def get_handle(self, ctx, member: discord.Member):
        if ctx.guild.id != GUILD_ID:
            return
        user = await vjudge_db.get_vjudge_handle_from_id(member.id)
        if user is None:
            await ctx.send(f"**Vjudge handle not set for {member.mention}**")
            return

        await ctx.send(f"**{member.mention}'s vjudge handle is `{user}`**")

    @vjudge.command(brief="get discord id from vjudge handle")
    async def get_id(self, ctx, handle: str):
        if ctx.guild.id != GUILD_ID:
            return
        user_id = await vjudge_db.get_id_from_vjudge_handle(handle)
        if user_id is None:
            await ctx.send(f"**Vjudge handle `{handle}` not found**")
            return

        user = await ctx.guild.fetch_member(user_id)
        await ctx.send(f"**`{handle}`'s discord id is {user.mention}**")

    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    @vjudge.command(brief="set vjudge handle for user")
    async def set_handle(self, ctx, member: discord.Member, handle: str):
        if ctx.guild.id != GUILD_ID:
            return
        other_user = await vjudge_db.get_id_from_vjudge_handle(handle)
        if other_user is not None and other_user != member.id:
            await ctx.send(
                f"**The handle `{handle}` is already taken by {self.bot.get_user(other_user) or other_user}**"
            )
            return

        await vjudge_db.add_vjudge_user(member.id, handle)
        await self.single_user_update(member)
        await ctx.send(
            f"**{member.mention}'s vjudge handle has been set to `{handle}`**"
        )

    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    @vjudge.command(brief="remove vjudge handle for user")
    async def remove_handle(self, ctx, member: discord.Member):
        if ctx.guild.id != GUILD_ID:
            return
        user = await vjudge_db.get_vjudge_user(member.id)
        if user is None:
            await ctx.send(f"**Vjudge handle not set for {member.mention}**")
            return

        await vjudge_db.remove_vjudge_user(member.id)
        await self.single_user_update(member)
        await ctx.send(f"**{member.mention}'s vjudge handle has been removed**")

    async def _get_bytecoin_value(self):
        bytecoin_value_channel = self.bot.get_channel(BYTECOIN_VALUE_CHANNEL_ID)
        name = bytecoin_value_channel.name
        value = float(name.split(":")[1].split(" ")[1])
        return value

    @staticmethod
    def tiers(guild, labels):
        result = {}
        for value, label in labels.items():
            matches = [r for r in guild.roles if r.name.startswith(label)]
            if len(matches) != 1:
                raise RuntimeError("Missing or ambiguous tier configuration")
            result[value] = matches[0]
        return result

    async def apply_coins(self, guild, rows):
        tiers = self.tiers(guild, {100: "Warren Buffet", 250: "Mark Zuckerberg",
                                   500: "Bill Gates", 1000: "Jeff Bezos", 2000: "Elon Musk"})
        for uid, row in rows.items():
            member = guild.get_member(uid)
            if not member or member.bot:
                continue  # Missing leaderboard entries and cache misses never clear roles.
            points = row["points"]
            tier = max((k for k in tiers if k <= points), default=0)
            desired = tiers.get(tier)
            held = [role for role in member.roles if role in tiers.values()]
            try:
                added = desired and desired not in held
                if added:
                    await member.add_roles(desired)
                obsolete = [r for r in held if r != desired]
                if obsolete:
                    await member.remove_roles(*obsolete)
                previous = self.last_role.get(uid)
                self.last_role[uid] = tier
                if added and previous != tier:
                    channel = self.bot.get_channel(BYTECOIN_CHANNEL_ID)
                    if not channel:
                        logger.warning("Bytecoin channel unavailable")
                        continue
                    await channel.send(
                        f"Congratulations {member.mention} on joining {desired.mention} "
                        f"with {points} Bytecoins!")
            except discord.HTTPException:
                logger.warning("Bytecoin role or notification failed")

    @tasks.loop(minutes=10)
    @safe_job
    async def reconcile_coins(self):
        guild = self.bot.get_guild(GUILD_ID)
        if not guild or guild.unavailable:
            return
        rows = await self.board.read()
        today = datetime.date.today()
        if self.last_backup != today:
            path = Path(constants.DATA_DIR, "backup", f"backup_{today}.json")
            path.parent.mkdir(exist_ok=True)
            if not path.exists():
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps({uid: r["points"] for uid, r in rows.items()}))
                temp.replace(path)
            self.last_backup = today
        try:
            await self.apply_coins(guild, rows)
        except RuntimeError:
            logger.warning("Check Bytecoin tier configuration")
        await update_channels(self.bot, rows)
        channel = self.bot.get_channel(TOTAL_BYTECOINS_CHANNEL_ID)
        if channel and time.monotonic() >= self.last_tvl + 1800:
            value = await self._get_bytecoin_value()
            total = sum(r["points"] for r in rows.values())
            await channel.edit(name=f"TVL: {int(value * total)} BDT")
            self.last_tvl = time.monotonic()

    @tasks.loop(minutes=5)
    @safe_job
    async def update_xp_roles(self):
        guild = self.bot.get_guild(GUILD_ID)
        tiers = self.tiers(guild, {10: "BCS Preliminary", 15: "BCS Written", 20: "BCS Cadre"})
        api = API(GUILD_ID)
        levels = {}
        async with asyncio.timeout(180):
            for page in range(100):
                players = (await api.levels.get_leaderboard_page(page))["players"]
                if not players:
                    break
                for player in players:
                    uid = int(player["id"])
                    if uid in levels or type(player["level"]) is not int:
                        raise ValueError("Invalid XP leaderboard")
                    levels[uid] = player["level"]
                await asyncio.sleep(1)
            else:
                raise ValueError("Incomplete XP leaderboard")
        previous = dict(await xp_db.get_all_users())
        for uid, level in levels.items():
            member = guild.get_member(uid)
            if not member or member.bot or level < 10:
                continue
            threshold = max(k for k in tiers if level >= k)
            role = tiers[threshold]
            try:
                if role not in member.roles:
                    await member.add_roles(role)
                obsolete = [r for r in member.roles if r in tiers.values() and r != role]
                if obsolete:
                    await member.remove_roles(*obsolete)
            except discord.HTTPException:
                logger.warning("XP role update failed")
                continue
            if previous.get(uid, 1) >= threshold:
                continue
            amount = {10: 30, 15: 40, 20: 50}[threshold]
            await self.request_awards(f"xp:{uid}:{threshold}", self.bot.user.id,
                f"Congratulations on reaching level {level} ({role.name})!", [(uid, amount)])
            await xp_db.add_user(uid, level)

    @tasks.loop(hours=24)
    @safe_job
    async def populate_contestants(self):
        guild = self.bot.get_guild(GUILD_ID)
        members = (await discord_common.roster(guild)).values()
        vjudge_contestants = await vjudge_db.get_all_vjudge_users()
        recorded = await league_db.get_league_contestants()

        batch = []
        for member in members:
            if member.bot:
                continue

            role = [role for role in member.roles if role.name in ALLOWED_ROLES]
            uni = role[0].name if len(role) > 0 else None
            name = member.name
            cf_handle = cf_common.user_db.get_handle(member.id, GUILD_ID)
            vjudge_handle = vjudge_contestants.get(member.id, None)
            handle = cf_common.user_db.get_handle(member.id, guild.id)
            if not handle:
                cf_rating = None
            else:
                user = cf_common.user_db.fetch_cf_user(handle)
                cf_rating = user.rating if user else None

            if not (uni or cf_handle or vjudge_handle or member.id in recorded):
                continue

            if not cf_handle:
                cf_handle = "N/A"
            if not vjudge_handle:
                vjudge_handle = "N/A"
            if not uni:
                uni = "N/A"
            if cf_rating is None:
                cf_rating = "N/A"
            batch.append((member.id, name, cf_handle, vjudge_handle, uni, cf_rating))

        for start in range(0, len(batch), 400):
            await league_db.add_contestants(batch[start:start + 400])

    async def single_user_update(self, member: discord.Member):
        if member.bot or member.guild.id != GUILD_ID:
            return

        guild = self.bot.get_guild(GUILD_ID)
        role = [role for role in member.roles if role.name in ALLOWED_ROLES]
        uni = role[0].name if len(role) > 0 else None
        name = member.name
        cf_handle = cf_common.user_db.get_handle(member.id, GUILD_ID)
        vjudge_handle = await vjudge_db.get_vjudge_handle_from_id(member.id)
        handle = cf_common.user_db.get_handle(member.id, guild.id)
        if not handle:
            cf_rating = None
        else:
            user = cf_common.user_db.fetch_cf_user(handle)
            cf_rating = user.rating if user else None

        if not (uni or cf_handle or vjudge_handle) and not await league_db.get_contestant(member.id):
            return

        if not cf_handle:
            cf_handle = "N/A"
        if not vjudge_handle:
            vjudge_handle = "N/A"
        if not uni:
            uni = "N/A"
        if cf_rating is None:
            cf_rating = "N/A"

        await league_db.add_contestant(
            member.id, name, cf_handle, vjudge_handle, uni, cf_rating
        )

    @commands.hybrid_group(brief="league commands", invoke_without_command=True)
    async def league(self, ctx):
        await ctx.send_help(ctx.command)

    @league.command(brief="start a new league")
    @commands.has_any_role(TLE_ADMIN, TLE_MODERATOR)
    @discord.app_commands.describe(season="Next internal season number (displayed BPL season + 3)",
                                   confirm="Choose True to close the current season and start the next")
    async def new(self, ctx, season: int, confirm: bool = False):
        if ctx.guild.id != GUILD_ID:
            return
        if not confirm:
            await ctx.send("No changes. Set confirm to true to start a new league.")
            return
        async with self.season_lock:
            current = (await league_db.get_current_season("BPL"))["season"]
            if season != current + 1:
                raise commands.BadArgument(f"Next season must be {current + 1}.")
            new_season = season
            await league_db.start_new_league("BPL", new_season)
        await ctx.send("New league started.", ephemeral=True)

        channel = self.bot.get_channel(LEAGUE_SEASON_CHANNEL_ID)
        if channel:
            await channel.edit(name=f"BPL Season: {new_season - 3}")

    @league.command(brief="Leaderboard for each season")
    async def leaderboard(self, ctx, season: int = None):
        if ctx.guild.id != GUILD_ID:
            return
        if season is None:
            season = (await league_db.get_current_season("BPL"))["season"]

        # generate the leaderboard
        results = await league_db.get_season_results(season, "BPL")
        contestants = await league_db.get_league_contestants()

        # get the ranklist
        ranklist = results

        # get the role of each contestant
        rolelist = []
        memberlist = []
        guild = self.bot.get_guild(GUILD_ID)

        leaderboard_ranklist = []
        for contestant_id, points, rank in ranklist:
            # if contestant_id not in contestants:
            #     print("missing:", contestant_id, member)
            #     continue
            #  NOT NEEDED, TO BE REMOVED
            name = contestants[contestant_id]["name"]
            uni = contestants[contestant_id]["university"]

            rating = contestants[contestant_id]["cf_rating"]

            leaderboard_ranklist.append((rank, name, uni, rating, points))

        discord_file = get_leaderboard_image(leaderboard_ranklist)
        leaderboard_url = "https://therealbcs.com/bpl?tab=leaderboard"

        embed = discord.Embed(
            title=f"Top 15 - BPL Season {season - 3}",
            description="Full Leaderboard: https://therealbcs.com/bpl?tab=leaderboard",
        )
        # embed.set_author(name=f"Full leaderboard: {leaderboard_url}", url=leaderboard_url)
        embed.set_image(url="attachment://leaderboard.png")
        embed.set_footer(
            text=f"BCS - Bangladesh Competitive Programming Society",
            icon_url="https://cdn.discordapp.com/icons/816054133999665272/14a75ae8ca8f1bcafe6d2f67479d2ad3.webp",
        )

        await ctx.send(file=discord_file, embed=embed)

    @league.command(brief="Show individual rank")
    async def rank(self, ctx: commands.Context, member: discord.Member = None):
        if ctx.guild.id != GUILD_ID:
            return
        if member == None:
            member = ctx.author

        contestant = await league_db.get_contestant(member.id)
        if contestant is None:
            await ctx.send("You are not a contestant.")
            return

        season = (await league_db.get_current_season("BPL"))["season"]
        results = await league_db.get_season_results(season, "BPL")

        rank = 0
        points = -1
        for contestant_id, contestant_points, contestant_rank in results:
            if contestant_id == member.id:
                rank = contestant_rank
                points = contestant_points
                break

        if points == -1:
            points = 0
            rank = len(results) + 1

        title = f"{member}\n"
        description = f"**Rank:** {rank}\n**Points:** {points}\n"
        embed = discord.Embed(title=title, description=description)
        embed.set_footer(text=f"BPL Season {season - 3}")

        await ctx.reply(embed=embed)

    async def cf_update(self, participated, rank, contest_id: int, contest_name):
        contest_url = f"https://codeforces.com/contest/{contest_id}"
        batch = []
        if "div. 3" in contest_name.lower():
            score_ub = 1000.0
            slope = 4
        elif "div. 4" in contest_name.lower():
            score_ub = 500.0
            slope = 4
        else:
            score_ub = 1800.0
            slope = 5

        for i, user_id in enumerate(participated):
            points = int(math.ceil(score_ub / (i + 1 + slope)))
            batch.append((user_id, rank[user_id], points))

        await league_db.replace_contest(contest_id, "CodeForces", contest_name, contest_url, batch)

    async def get_member(self, user_id):
        member = await league_db.get_contestant(user_id)
        name = member["name"]
        cf_handle = member["cf_handle"]
        vjudge_handle = member["vjudge_handle"]
        university = member["university"]
        return name, cf_handle, vjudge_handle, university


async def setup(bot):
    await bot.add_cog(BCS(bot))
