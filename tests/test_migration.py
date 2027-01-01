"""No gateway login, network writes, production credentials or live database."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from tle import constants
from tle.util.reputation import Leaderboard, Requests, Unavailable, check_balance

with patch("google.oauth2.service_account.Credentials.from_service_account_file"), \
        patch("google.cloud.firestore.AsyncClient"):
    from tle.__main__ import BCSBot
    from tle.util import cache_system2, codeforces_common as common, discord_common as dc, events
    from tle.util.db import UserDbConn


# Legacy command inventory including aliases and default help, excluding groups and starboard.
LEGACY = {
    "": """help upsolve gimme stalk mashup gitgud gitlog gotgud nogud _nogud vc fullsolve
        teamrate ranklist ratedvc _unregistervc set_ratedvc_channel get_ratedvc_channel
        vcratings vcrating _updatestatus gudgitters gitgudders role privacy settz""",
    "bcs": "hello ranklist contest_update contest_update2 gift giftcc giftssc update_ssc_result",
    "league": "new leaderboard rank",
    "vjudge": "identify get_handle get_id set_handle remove_handle",
    "cache": "contests problems ratingchanges problemsets",
    "clist": "future active finished",
    "remind": "here reset_judges_settings settings on off subscribe unsubscribe clear",
    "duel": """register selfregister challenge decline withdraw accept complete draw profile
        vshistory versushistory history recent ongoing ranklist invalidate _invalidate rating""",
    "plot": """rating extreme solved hist curve scatter chilli distrib cfdistrib centile
        howgud country visualrank speed""",
    "handle": "set link identify get rget remove unlink unmagic unmagic_all list pretty refresh",
    "roleupdate": "now auto publish",
    "meta": "restart kill ping git uptime guilds",
}

GID = 123456789123456789
UID = GID + 1
USER = dict(id=str(UID), username="Tester", discriminator="0", avatar=None)
ROLE = dict(id="77", name="Gifter", permissions="0", position=1, color=0,
            hoist=False, managed=False, mentionable=False)


class BotTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, GUILD_ID=str(GID), MOD_CHANNEL_ID="1",
                                     BYTECOIN_CHANNEL_ID="2", BCS_PRIZES_CHANNEL_ID="3",
                                     GIFT_ROLE="Gifter"))
        os.environ.pop("LOGGING_COG_CHANNEL_ID", None)
        self.enterContext(patch.object(constants, "DB_DIR", temp))
        self.enterContext(patch("PIL.ImageFont.truetype"))
        self.db = UserDbConn(":memory:")
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(common, "user_db", self.db))
        self.bot = await self.enterAsyncContext(BCSBot(GID))
        await self.bot.load_commands()
        self.bcs = self.bot.get_cog("BCS")
        self.send = self.enterContext(patch.object(commands.Context, "send", new_callable=AsyncMock))
        self.defer = self.enterContext(patch.object(commands.Context, "defer", new_callable=AsyncMock))
        self.state = self.bot._connection
        self.state.user = discord.ClientUser(state=self.state, data=dict(USER, id="90", bot=True))
        self.guild = self.state._add_guild_from_data(dict(
            id=str(GID), name="Fixture", roles=[dict(ROLE, id=str(GID), name="@everyone"), ROLE,
                                                 dict(ROLE, id="78", name=constants.TLE_MODERATOR)],
            member_count=1, channels=[], members=[dict(user=USER, flags=0, roles=[])]))

    async def invoke(self, name, options=(), roles=(), resolved=None):
        root, *sub = name.split()
        data = dict(name=root, id="42", type=1, guild_id=str(GID), resolved=resolved or {},
                    options=[dict(type=t, name=k, value=v) for t, k, v in options])
        if sub:
            data["options"] = [dict(name=sub[0], type=1, options=data["options"])]
        payload = dict(id=str(discord.utils.time_snowflake(discord.utils.utcnow())), type=2,
                       version=1, application_id="90", token="offline", attachment_size_limit=1024,
                       guild_id=str(GID), channel=dict(id="3", type=0, name="test", position=1, permission_overwrites=[]),
                       member=dict(user=USER, flags=0, roles=list(roles)), data=data)
        interaction = discord.Interaction(data=payload, state=self.state)
        await self.bot.tree._call(interaction)
        await asyncio.sleep(0)
        return interaction

    def test_surface(self):
        self.assertEqual(self.bot.intents.value, 3)
        self.assertFalse(self.bot.tree.get_commands())
        self.assertFalse(self.bot.get_cog("Starboard"))
        leaves = {c.qualified_name: c for c in self.bot.tree.walk_commands(guild=self.bot.target)
                  if isinstance(c, discord.app_commands.Command)}
        baseline = {f"{g} {name}".strip() for g, names in LEGACY.items() for name in names.split()}
        self.assertEqual(set(leaves), baseline | {"bcs balance", "bcs pending", "bcs claim",
                                                  "bcs settle", "bcs reopen"})
        for c in leaves.values():
            self.assertIsNotNone(c.binding)
            self.assertLessEqual(len(c.description), 100)
        for root in self.bot.tree.get_commands(guild=self.bot.target):
            payload = root.to_dict(self.bot.tree)
            self.assertLessEqual(len(payload.get("options", [])), 25)
            self.assertLess(len(json.dumps(payload)), 8000)
        self.assertEqual([p.type.value for p in leaves["remind here"].parameters], [8, 4, 3])
        self.assertEqual([p.type.value for p in leaves["duel challenge"].parameters], [6, 3])
        for name in ("handle unlink", "handle link", "meta kill", "league new", "bcs gift",
                     "bcs settle", "bcs reopen", "bcs contest_update", "cache contests", "remind here"):
            self.assertTrue(leaves[name].wrapped.checks)

    async def test_no_inbound_content_hooks(self):
        import ast
        self.assertFalse(self.bot.intents.messages)
        self.assertFalse(self.bot.intents.message_content)
        self.assertFalse(self.bot.intents.presences)
        self.assertFalse(self.bot.intents.reactions)
        for module in self.bot.extensions.values():
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    self.assertNotIn(node.name, ("on_message", "on_raw_reaction_add", "on_raw_message_delete"))
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, ("content", "attachments", "embeds", "selfbot", "wait_for"))

    async def test_real_dispatch(self):
        await self.invoke("privacy")
        self.assertIn("therealbcs.com/privacy", self.send.call_args.args[0])
        await self.invoke("help", [(3, "command", "handle")])
        self.assertIn("/handle identify", self.send.call_args.args[0])
        await self.invoke("bcs hello")
        self.assertIn(str(UID), self.send.call_args.args[0])
        self.assertEqual(self.defer.await_count, 3)

    async def test_gift_permissions_and_retry(self):
        options = [(6, "member", str(UID)), (4, "amount", 23), (3, "reference", "round-9")]
        resolved = dict(users={str(UID): USER}, members={str(UID): dict(flags=0, roles=[])})
        await self.invoke("bcs gift", options, resolved=resolved)
        self.assertFalse(self.bcs.requests.pending(0))
        self.assertIn("permission", self.send.call_args.args[0])
        for _ in range(2):
            await self.invoke("bcs gift", options, ["77"], resolved)
        self.assertEqual(len(self.bcs.requests.pending(0)), 1)
        await self.invoke("bcs claim", [(4, "number", 1)], ["77"])
        self.assertEqual(self.bcs.requests.get(1)["status"], "pending")

    async def test_giftcc_rejects_nonpositive_prizes_before_splitting(self):
        ids = [str(UID+i) for i in range(3)]
        resolved = dict(users={i: dict(USER, id=i) for i in ids},
                        members={i: dict(flags=0, roles=[]) for i in ids})
        entrants = [(6, name, i) for name, i in zip(("first", "second", "third"), ids)]
        with patch.object(self.bcs.board, "read", AsyncMock(return_value={UID: {"points": 10}})) as read:
            for amount in (-1, 0, -99):
                options = [(3, "reference", "cc1"), (4, "amount", amount)] + entrants
                await self.invoke("bcs giftcc", options, ["77"], resolved)
                self.assertIn("positive", self.send.call_args.kwargs["embed"].description)
            read.assert_not_awaited()
            self.assertFalse(self.bcs.requests.pending(0))
            await self.invoke("bcs gift", [(6, "member", ids[0]), (4, "amount", -1),
                                           (3, "reference", "debit")], ["77"], resolved)
            self.assertEqual(json.loads(self.bcs.requests.get(1)["awards"]), [[UID, -1]])

    async def test_reopen_requires_staff_and_unpaid_confirmation(self):
        queue = self.bcs.requests
        row, _ = queue.submit("cf:123", 1, "Round", [(UID, 30)])
        number = row["id"]
        queue.claim(number, 9)
        queue.settle(number, 9, False)
        for role, confirm in [("77", True), ("78", False), ("78", True)]:
            await self.invoke("bcs reopen", [(4, "number", number),
                                             (5, "confirmed_unpaid", confirm)], [role])
            if role == "77" or not confirm:
                self.assertFalse(queue.pending(0))
        self.assertTrue(self.defer.call_args.kwargs["ephemeral"])
        self.assertIn("pending again", self.send.call_args.args[0])
        reopened, = queue.pending(0)
        self.assertEqual(reopened["id"], number)
        self.assertIsNone(reopened["operator"])
        self.assertEqual(reopened["awards"], row["awards"])
        self.assertEqual(reopened["status"], "pending")

    async def test_roster(self):
        handles = self.bot.get_cog("Handles")
        self.db.set_handle(UID, GID, "abc")
        self.db.set_handle(UID + 1, GID, "def")

        async def fetch(*, limit):
            self.assertIsNone(limit)
            yield NS(id=UID)

        guild = NS(id=GID, member_count=2, unavailable=False, fetch_members=fetch)
        with self.assertRaises(commands.UserInputError):
            await handles.reconcile(guild)
        self.assertEqual(len(self.db.get_handles_for_guild(GID)), 2)
        guild.member_count = 1
        await handles.reconcile(guild)
        self.assertEqual(self.db.get_handles_for_guild(GID), [(UID, "abc")])
        await handles.on_raw_member_remove(NS(guild_id=GID, user=NS(id=UID)))
        self.assertEqual(self.db.get_handles_for_guild(GID), [])
        with patch.object(handles, "_update_ranks", new_callable=AsyncMock) as update:
            await handles.on_member_join(NS(guild=guild, id=UID))
            update.assert_awaited_once_with(guild, [(UID, "abc")])
        self.assertEqual(self.db.get_handles_for_guild(GID), [(UID, "abc")])

    async def test_contest_prizes(self):
        rows = []
        for i in range(6):
            self.db.set_handle(UID+i, GID, f"h{i}")
            rows.append(NS(party=NS(ghost=False, members=[NS(handle=f"H{i}")],
                                    participantType="CONTESTANT" if i else "OUT_OF_COMPETITION")))
        guild = NS(id=GID, get_member=lambda uid: None, fetch_member=AsyncMock(return_value=NS()))
        ctx = NS(guild=guild, author=NS(id=UID))
        with patch.object(common.cf.contest, "standings", new_callable=AsyncMock) as standings, \
                patch.object(self.bcs, "cf_update", new_callable=AsyncMock) as record:
            standings.return_value = (NS(phase="FINISHED"), [], rows)
            await asyncio.gather(*(self.bcs.record_contest(ctx, 42, "Global", prizes=True) for _ in range(2)))
            record.assert_awaited_once()
            award = self.bcs.requests.find("cf:42")
            self.assertEqual(json.loads(award["awards"]), [[UID+i+1, v] for i, v in enumerate([35,30,25,20,15])])
            self.bcs.requests.claim(award["id"], UID)
            self.bcs.requests.settle(award["id"], UID, False)
            await self.bcs.record_contest(ctx, 42, "Global", prizes=True)
            self.assertFalse(self.bcs.requests.pending(0))
            self.bcs.requests.reopen(award["id"], UID)
            await self.bcs.record_contest(ctx, 42, "Global", prizes=True)
            recovered, = self.bcs.requests.pending(0)
            self.assertEqual(recovered["standings"], award["standings"])
            record.assert_awaited_once()
            guild.fetch_member.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                await self.bcs.record_contest(ctx, 43, "Div. 3", prizes=True)
            record.assert_awaited_once()
            self.assertIsNone(self.bcs.requests.find("cf:43"))

    async def test_role_changes(self):
        roles = [NS(name=n, mention=n) for n in ("Warren Buffet","Mark Zuckerberg","Bill Gates",
                                                  "Jeff Bezos","Elon Musk")]
        member = NS(bot=False, roles=[roles[0]], mention="@test", add_roles=AsyncMock(),
                    remove_roles=AsyncMock())
        guild = NS(roles=roles, get_member=lambda uid: member)
        channel = NS(send=AsyncMock())
        with patch.object(self.bot, "get_channel", return_value=channel):
            await self.bcs.apply_coins(guild, {})
            member.remove_roles.assert_not_awaited()
            await self.bcs.apply_coins(guild, {UID: {"points": 500}})
            member.add_roles.assert_awaited_once_with(roles[2])
            member.remove_roles.assert_awaited_once_with(roles[0])
            member.roles = [roles[2]]
            await self.bcs.apply_coins(guild, {UID: {"points": 500}})
            channel.send.assert_awaited_once()
            member.add_roles.assert_awaited_once()

    async def test_staff_checks_and_automatic_announcement(self):
        with patch("os._exit") as stop:
            await self.invoke("meta kill")
            stop.assert_not_called()
        self.assertIn("permission", self.send.call_args.args[0])
        await self.invoke("duel selfregister")
        self.assertFalse(self.db.is_duelist(UID))
        with self.assertRaises(commands.NoPrivateMessage):
            await self.bot.in_guild(NS(interaction=object(), guild=None))
        with self.assertRaises(commands.NoPrivateMessage):
            await self.bot.in_guild(NS(interaction=object(), guild=NS(id=GID+1)))
        row, _ = self.bcs.requests.submit("cf:123", 1, "Test round", [(UID, 30)])
        number = row["id"]
        self.bcs.requests.claim(number, UID)
        ctx = NS(author=NS(id=UID), send=AsyncMock())
        channel = NS(send=AsyncMock())
        with patch.object(self.bot, "get_channel", return_value=channel):
            await self.bcs.settle(ctx, number, True)
            with self.assertRaises(commands.BadArgument):
                await self.bcs.settle(ctx, number, True)
            channel.send.assert_awaited_once()

    async def test_splits_and_balance(self):
        ctx = NS(author=NS(id=UID), send=AsyncMock())
        entrants = [NS(id=i) for i in (11, 12, 13)]
        await self.bcs.giftcc(ctx, "cc", 120, *entrants)
        await self.bcs.giftssc(ctx, "ssc", *entrants)
        first, second = self.bcs.requests.pending(0)
        self.assertEqual(json.loads(first["awards"]), [[11,40],[12,35],[13,30]])
        self.assertEqual(json.loads(second["awards"]), [[11,25],[12,20],[13,15]])
        with self.assertRaises(commands.BadArgument):
            await self.bcs.giftssc(ctx, "dup", entrants[0], entrants[0])
        with patch.object(self.bcs.board, "read", AsyncMock(return_value={11: {"points": 3}})):
            self.assertEqual(await self.bcs._get_user_bytecoins(entrants[0]), 3)
            for user in entrants:
                with self.assertRaises(commands.BadArgument):
                    await self.bcs.gift(ctx, user, -4, "overdraft")
        self.assertEqual(len(self.bcs.requests.pending(0)), 2)

    async def test_cf_recommendation(self):
        self.db.set_handle(UID, GID, "tester")
        cache = NS(problem_cache=NS(problems=[]))
        with patch.object(common, "cache2", cache), \
                patch.object(common.cf.user, "status", AsyncMock(return_value=[])) as query, \
                patch.object(self.db, "fetch_cf_user", return_value=NS(effective_rating=1700)):
            await self.invoke("gimme", [(3, "args", "+math ~dp 1700")])
            query.assert_awaited_once_with(handle="tester")
            self.assertIn("Problems not found", self.send.call_args.kwargs["embed"].description)
        self.assertEqual(dc.split_options('"United States" Bangladesh'), ["United States", "Bangladesh"])
        with self.assertRaises(commands.BadArgument):
            dc.split_options('"broken')

    async def test_virtual_contest_incomplete(self):
        self.db.set_handle(UID, GID, "tester")
        self.db.set_rated_vc_channel(GID, 3)
        vc = self.db.create_rated_vc(100, 0, 1, GID, [UID])
        cache = NS(ranklist_cache=NS(generate_vc_ranklist=AsyncMock(return_value=NS(delta_by_handle={}))))
        cog = self.bot.get_cog("Contests")
        channel = NS(guild=self.guild, send=AsyncMock())
        with patch.object(common, "cache2", cache), patch.object(self.bot, "get_channel", return_value=channel):
            await cog._watch_rated_vc(vc)
            await cog._watch_rated_vc(vc)
        channel.send.assert_awaited_once()
        self.assertIn(vc, self.db.get_ongoing_rated_vc_ids())
        self.assertEqual([int(uid) for uid in self.db.get_rated_vc_user_ids(vc)], [UID])
        self.assertEqual(self.db.get_vc_rating_history(UID), [])

    async def test_league_rank_and_update(self):
        import tle.cogs.bcs as bcs
        league = AsyncMock()
        league.get_current_season.return_value = {"type":"BPL", "season":4}
        league.get_season_results.return_value = [(UID, 300, 1)]
        ctx = NS(guild=self.guild, author=NS(id=UID), reply=AsyncMock(), send=AsyncMock())
        with patch.object(bcs, "league_db", league):
            await self.bcs.rank(ctx)
            self.assertIn("300", ctx.reply.call_args.kwargs["embed"].description)
            await self.bcs.new(ctx, 5, False)
            league.start_new_league.assert_not_awaited()
            await self.bcs.new(ctx, 5, True)
            league.start_new_league.assert_awaited_once_with("BPL", 5)
            await self.bcs.cf_update([UID], {UID:3}, 9, "Div. 3")
            self.assertEqual(league.replace_contest.call_args.args[-1], [(UID,3,200)])

    async def test_xp_retry_and_university(self):
        import tle.cogs.bcs as bcs
        roles = [NS(name=n, id=i) for i, n in enumerate(
            ("BCS Preliminary", "BCS Written", "BCS Cadre", "BUET"))]
        guild = NS(id=GID, roles=roles)
        member = NS(id=UID, name="tester", guild=guild, bot=False,
                    roles=roles[2:], add_roles=AsyncMock(), remove_roles=AsyncMock())
        guild.get_member = lambda uid: member
        api = NS(levels=NS(get_leaderboard_page=AsyncMock(side_effect=[
            {"players":[{"id":str(UID),"level":20}]}, {"players":[]}]*3)))
        xp = AsyncMock()
        xp.get_all_users.return_value = []
        with patch.object(self.bot, "get_guild", return_value=guild), \
                patch.object(bcs, "API", return_value=api), patch.object(bcs, "xp_db", xp), \
                patch.object(bcs, "vjudge_db", AsyncMock(get_vjudge_handle_from_id=AsyncMock(return_value=None))), \
                patch.object(bcs, "league_db", AsyncMock()) as league, patch("asyncio.sleep", AsyncMock()):
            await self.bcs.update_xp_roles()
            # A retry before the external checkpoint becomes visible reuses the request.
            await self.bcs.update_xp_roles()
            self.assertEqual(len(self.bcs.requests.pending(0)), 1)
            self.bcs.requests.claim(1, UID)
            self.bcs.requests.settle(1, UID, False)
            xp.get_all_users.return_value = [(UID, 20)]
            xp.add_user.reset_mock()
            await self.bcs.update_xp_roles()
            xp.add_user.assert_not_awaited()
            self.assertFalse(self.bcs.requests.pending(0))
            self.bcs.requests.reopen(1, UID)
            self.assertEqual(len(self.bcs.requests.pending(0)), 1)
            self.assertEqual(json.loads(self.bcs.requests.get(1)["awards"]), [[UID, 50]])
            await self.bcs.on_member_update(NS(roles=[]), member)
            league.add_contestant.assert_awaited_once_with(UID,"tester","N/A","N/A","BUET","N/A")

    async def test_vc_recovers_without_restart_and_rates_once(self):
        self.db.set_handle(UID, GID, "tester")
        self.db.set_rated_vc_channel(GID, 3)
        vc = self.db.create_rated_vc(100, 0, 1, GID, [UID])
        ranklist = NS(delta_by_handle={"tester": 25})
        missing = NS(delta_by_handle={})
        fetch = AsyncMock(side_effect=[missing, missing, ranklist])
        cache = NS(ranklist_cache=NS(generate_vc_ranklist=fetch),
                   contest_cache=NS(get_contest=lambda cid: NS(name="Contest", url="https://example.org")))
        cog = self.bot.get_cog("Contests")
        channel = NS(guild=self.guild, send=AsyncMock())
        before = self.db.get_vc_rating(UID)
        with patch.object(common, "cache2", cache), patch.object(self.bot, "get_channel", return_value=channel), \
                patch.object(common.cf.user, "status", AsyncMock(return_value=[])), \
                patch.object(cog, "_show_ranklist", AsyncMock()):
            for _ in range(2):
                await cog._watch_rated_vcs_task.manual_trigger()
            channel.send.assert_awaited_once()
            self.assertEqual(self.db.get_vc_rating_history(UID), [])
            await cog._watch_rated_vcs_task.manual_trigger()
            await cog._watch_rated_vcs_task.manual_trigger()
        self.assertEqual(fetch.await_count, 3)
        self.assertNotIn(vc, cog.warned_vcs)
        self.assertEqual(len(self.db.get_vc_rating_history(UID)), 1)
        self.assertEqual(self.db.get_vc_rating(UID), before + 25)
        self.assertFalse(self.db.get_ongoing_rated_vc_ids())
        other = self.db.create_rated_vc(101, 0, 1, GID, [UID])
        cog.warned_vcs.add(other)
        await cog._unregistervc(NS(send=AsyncMock()), NS(id=UID, mention="tester"))
        await cog._watch_rated_vc(other)
        self.assertFalse(self.db.get_ongoing_rated_vc_ids())
        self.assertEqual(self.db.get_vc_rating(UID), before + 25)

    async def test_no_changes_on_feed_failure(self):
        with patch.object(self.bot, "get_guild", return_value=self.guild), \
                patch.object(self.bcs.board, "read", side_effect=Unavailable()), \
                patch.object(self.bcs, "apply_coins", new_callable=AsyncMock) as apply:
            await self.bcs.reconcile_coins()
            apply.assert_not_awaited()


    async def test_rank_roles_and_race(self):
        cog = self.bot.get_cog("Handles")
        new_role, old_role = NS(name="Expert"), NS(name="Pupil")
        member = NS(id=UID, roles=[old_role], remove_roles=AsyncMock(), add_roles=AsyncMock())
        guild = NS(id=GID, get_member=lambda uid: None, fetch_member=AsyncMock(return_value=member),
                   roles=[new_role, old_role], unavailable=False, member_count=1)
        with patch.object(common.cf.user, "info", new_callable=AsyncMock) as info, \
                patch.object(self.db, "cache_cf_user"):
            info.return_value = []
            with self.assertRaises(commands.CommandError):
                await cog._update_ranks(guild, [(UID, "a")])
            member.remove_roles.assert_not_awaited()
            info.return_value = [NS(handle="A", rank=NS(title="Expert"))]
            await cog._update_ranks(guild, [(UID, "a")])
            member.add_roles.assert_awaited_once_with(new_role, reason="Codeforces rank update")
            member.remove_roles.assert_awaited_once_with(old_role, reason="Codeforces rank update")

        async def changing_roster(*, limit):
            yield member
            await cog.on_raw_member_remove(NS(guild_id=GID, user=member))

        guild.fetch_members = changing_roster
        self.db.set_handle(UID,GID,"a")
        with self.assertRaises(commands.CommandError):
            await cog.reconcile(guild)
        self.assertFalse(self.db.get_handles_for_guild(GID))

    async def test_plot_and_buttons(self):
        from tle.util import paginator
        with patch.object(constants, "TEMP_DIR", constants.DB_DIR), \
                patch.object(self.db, "get_cf_users_for_guild", return_value=[
                    (UID, NS(country="Bangladesh", rating=2000))]):
            await self.invoke("plot country")
            result = self.send.call_args.kwargs["file"]
            self.assertEqual(result.fp.read(4), b"\x89PNG")
            result.close()
        view = paginator.Pages([("first", None), ("second", None)], 30)
        click = NS(response=AsyncMock())
        await view.next_page.callback(click)
        click.response.edit_message.assert_awaited_once_with(content="second", embed=None, view=view)
        view.stop()

    async def test_duel_and_reminders(self):
        self.db.set_handle(UID, GID, "tester")
        with patch.object(constants, "ALLOW_DUEL_SELF_REGISTER", True):
            await self.invoke("duel selfregister")
        self.assertTrue(self.db.is_duelist(UID))
        self.assertEqual(dc.reminder_times(5, "30 60"), [5, 30, 60])
        with self.assertRaises(commands.BadArgument):
            dc.reminder_times(5, "bad")
        ctx = NS(guild=self.guild, channel=NS(id=1), send=AsyncMock())
        reminders = self.bot.get_cog("Reminders")
        await reminders.here(ctx, NS(id=77, mentionable=True), 5, "30 60")
        self.assertEqual(reminders.guild_map[GID].before, [60,30,5])

    async def test_firestore_failure_does_not_delete_previous_results(self):
        from tle.util.db import bcs_db_conn as db
        client = Mock()
        existing = NS(reference=NS(id="123"), to_dict=lambda: {"timestamp": 42})
        collection = client.collection.return_value
        collection.where.return_value.where.return_value.get = AsyncMock(return_value=[existing])
        old = NS(reference=AsyncMock())
        collection.where.return_value.get = AsyncMock(return_value=[old])
        collection.get = AsyncMock(return_value=[])
        batch = client.batch.return_value
        batch.commit = AsyncMock(side_effect=TimeoutError)
        with patch.object(db, "client", client), self.assertRaises(TimeoutError):
            await db.LeagueDBConn().replace_contest(23, "CodeForces", "Round", "url", [(UID, 10, 35)])
        old.reference.delete.assert_not_awaited()
        batch.delete.assert_called_once_with(old.reference)
        self.assertEqual(batch.set.call_args.args[1]["timestamp"], 42)

    async def test_command_errors_redacted(self):
        ctx = NS(send=AsyncMock(), command="bcs gift")
        error = commands.CommandInvokeError(RuntimeError("private-option"))
        with self.assertLogs("tle.util.discord_common", level="ERROR") as logs:
            await dc.bot_error_handler(ctx, error)
        self.assertNotIn("private-option", str(logs.output))
        self.assertNotIn("private-option", str(ctx.send.call_args))


class StartupTest(unittest.IsolatedAsyncioTestCase):
    async def test_first_rating_update_reaches_queue_once_across_ready_events(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, GUILD_ID=str(GID), MOD_CHANNEL_ID="1",
                                     BYTECOIN_CHANNEL_ID="2", BCS_PRIZES_CHANNEL_ID="3"))
        self.enterContext(patch.multiple(constants, DB_DIR=tmp, USER_DB_FILE_PATH=":memory:",
                                         CACHE_DB_FILE_PATH=":memory:",
                                         CONTEST_WRITERS_JSON_FILE_PATH=tmp + "/empty.json"))
        self.enterContext(patch.multiple(common, _initialize_done=False, _caches_started=False,
                                         user_db=None, cache2=None, event_sys=events.EventSystem(),
                                         _contest_id_to_writers_map=None))
        self.enterContext(patch("PIL.ImageFont.truetype"))
        cf = common.cf
        now = int(time.time())
        contest = cf.Contest(888, "Mock Global Round", now-7400, 7200, "CF", "FINISHED", None)
        change = cf.RatingChange(888, contest.name, "tester", 1, now, 1400, 1500)
        party = NS(ghost=False, participantType="CONTESTANT", members=[NS(handle="tester")])
        self.enterContext(patch.object(cf, "initialize", AsyncMock()))
        self.enterContext(patch.object(cf, "_query_api", AsyncMock(side_effect=AssertionError("offline"))))
        self.enterContext(patch.object(cf.contest, "list", AsyncMock(return_value=[contest])))
        ratings = self.enterContext(patch.object(cf.contest, "ratingChanges", AsyncMock(return_value=[change])))
        self.enterContext(patch.object(cf.contest, "standings",
                                       AsyncMock(return_value=(contest, [], [NS(party=party)]))))
        self.enterContext(patch.object(cf.problemset, "problems", AsyncMock(return_value=([], []))))
        self.enterContext(patch.object(cache_system2.RanklistCache, "_fetch", AsyncMock(return_value={})))
        self.enterContext(patch.object(dc, "presence", AsyncMock()))

        async with BCSBot(GID) as bot:
            await bot.setup_hook()
            self.addCleanup(common.user_db.close)
            self.addCleanup(common.cache2.conn.conn.close)
            self.assertEqual(len(bot.tree.get_commands(guild=bot.target)), 37)
            listeners = common.event_sys.listeners_by_event[events.RatingChangesUpdate]
            self.assertEqual(len(listeners), 1)
            cache = common.cache2.rating_changes_cache
            self.assertFalse(cache._update_task.running)
            self.assertFalse(cache.has_rating_changes_saved(contest.id))
            common.user_db.set_handle(UID, GID, "tester")
            common.user_db.set_rankup_channel(GID, 3)
            member = NS(id=UID, roles=[], mention="@tester")
            channel = NS(send=AsyncMock())
            guild = NS(id=GID, roles=[], unavailable=False, get_channel=lambda _: channel,
                       get_member=lambda _: member)
            bot._connection.user = discord.ClientUser(state=bot._connection, data=dict(USER, id="90", bot=True))
            bcs = bot.get_cog("BCS")
            before = asyncio.all_tasks()
            try:
                with patch.object(bot, "get_guild", return_value=guild), \
                        patch.object(bot, "get_command", return_value=AsyncMock()), \
                        patch("tle.cogs.bcs.league_db.replace_contest", new_callable=AsyncMock) as write:
                    await bot.on_guild_available(guild)
                    self.assertFalse(cache._update_task.running)
                    bot._handle_ready()
                    await bot.on_ready()
                    async with asyncio.timeout(3):
                        while not bcs.requests.pending(0):
                            await asyncio.sleep(0.01)
                    await bot.on_ready()
                    await bot.on_guild_available(guild)
                    self.assertTrue(cache.has_rating_changes_saved(contest.id))
                    ratings.assert_awaited_once()
                    write.assert_awaited_once()
                    row, = bcs.requests.pending(0)
                    self.assertEqual(row["reference"], "cf:888")
                    self.assertEqual(json.loads(row["awards"]), [[UID, 35]])
            finally:
                spawned = asyncio.all_tasks() - before
                for task in spawned:
                    task.cancel()
                await asyncio.gather(*spawned, return_exceptions=True)
        self.assertFalse(listeners)

    async def test_unavailable_target_defers_polling_until_restored(self):
        start = self.enterContext(patch.object(common, "start_caches", AsyncMock()))
        async with BCSBot(GID) as bot:
            bot._handle_ready()
            guild = NS(id=GID, unavailable=True)
            with patch.object(bot, "get_guild", return_value=guild), patch.object(dc, "presence", AsyncMock()):
                await bot.on_ready()
                await bot.on_guild_available(NS(id=GID+1))
                start.assert_not_awaited()
                guild.unavailable = False
                await bot.on_guild_available(guild)
                start.assert_awaited_once()


class ReputationTest(unittest.IsolatedAsyncioTestCase):
    async def test_pages_and_cooldown(self):
        board = Leaderboard(12)
        def page(start, size):
            return [dict(rank=i, user_id=str(i), points=2000-i, username="tester")
                    for i in range(start, start+size)]
        board._page = AsyncMock(side_effect=[page(100*i+1,100) for i in range(6)] + [page(601,2)])
        with patch("asyncio.sleep", AsyncMock()):
            rows = await board.read()
        self.assertEqual(check_balance(rows, 602, 0), 1398)
        self.assertEqual(board._page.await_count, 7)
        with self.assertRaises(Unavailable):
            await board.read()
        for bad in ([], {}, [dict(user_id=1)], [dict(rank=1, user_id=1, username="x", points=True)]):
            board.next_read = 0
            board._page = AsyncMock(return_value=bad)
            with self.assertRaises(Unavailable):
                await board.read()
        for failure in (TimeoutError(), page(1, 5), page(103, 3)):
            board.next_read = 0
            board._page = AsyncMock(side_effect=[page(1, 100), failure])
            with patch("asyncio.sleep", AsyncMock()), self.assertRaises(Unavailable):
                await board.read()

    def test_concurrent_claims_and_restart(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "queue.db"
        a, b = Requests(path), Requests(path)
        self.addCleanup(a.db.close)
        self.addCleanup(b.db.close)
        first, created = a.submit("x", 1, "one", [(20,10)])
        self.assertTrue(created)
        self.assertFalse(b.submit("x", 1, "one", [(20,10)])[1])
        with self.assertRaises(commands.BadArgument):
            b.submit("x", 1, "one", [(20,20)])
        second, _ = b.submit("y", 1, "two", [(20,11)])
        a.claim(first["id"], 3)
        for row in [first, second]:
            with self.assertRaises(commands.BadArgument):
                b.claim(row["id"], 4)
        with self.assertRaises(commands.BadArgument):
            b.settle(first["id"], 4, True)
        b.settle(first["id"], 3, True)
        a.claim(second["id"], 4)
        self.assertEqual(len(b.pending(0)), 1)

    def test_reopen_keeps_audit_and_claim_exclusion_after_restart(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "queue.db"
        queue = Requests(path)
        row, _ = queue.submit("xp:20:10", 1, "XP", [(20, 30)])
        number = row["id"]
        queue.claim(number, 3)
        cancelled = queue.settle(number, 3, False)
        queue.reopen(number, 4)
        queue.db.close()

        queue = Requests(path)
        self.addCleanup(queue.db.close)
        other, _ = queue.submit("other", 1, "Gift", [(20, 1)])
        queue.claim(other["id"], 5)
        with self.assertRaises(commands.BadArgument):
            queue.claim(number, 4)
        queue.settle(other["id"], 5, True)
        for status in ("pending", "claimed", "paid"):
            self.assertEqual(queue.get(number)["status"], status)
            with self.assertRaises(commands.BadArgument):
                queue.reopen(number, 4)
            if status == "pending":
                queue.claim(number, 4)
            elif status == "claimed":
                queue.settle(number, 4, True)
        self.assertFalse(queue.submit("xp:20:10", 1, "XP", [(20, 30)])[1])
        self.assertFalse(queue.pending(0))
        audit, = queue.db.execute("SELECT * FROM payout_reopens").fetchall()
        self.assertEqual(audit["payout"], number)
        self.assertEqual(audit["cancelled_by"], "3")
        self.assertEqual(audit["cancelled_at"], cancelled["closed"])
        self.assertEqual(audit["reopened_by"], "4")
        self.assertIsNotNone(audit["reopened_at"])

    async def test_stale_cache_and_rate_limit(self):
        board = Leaderboard(42)
        session = Mock()
        response = Mock(status=200, headers={"Age": "30"})
        session.get.return_value = AsyncMock()
        session.get.return_value.__aenter__.return_value = response
        with self.assertRaises(Unavailable):
            await board._page(session, 0)
        response.status = 429
        response.headers = {"Retry-After":"600"}
        with patch("time.monotonic", return_value=100), self.assertRaises(Unavailable):
            await board._page(session, 0)
        self.assertEqual(board.next_read, 700)
        response.json.assert_not_called()
