"""Exercise the Linux image and local databases without a Discord connection."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


def check_environment():
    if os.getenv("FIRESTORE_EMULATOR_HOST") != "firestore:8080":
        raise RuntimeError("Run inside the staging Compose network")
    if any(os.getenv(key) for key in ("BOT_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS")):
        raise RuntimeError("Staging checks must run without credentials")
    if any(Path(name).exists() for name in ("environment", "therealbcs-firebase.json")):
        raise RuntimeError("Do not mount production files in staging")


async def smoke():
    check_environment()
    from PIL import Image
    from tle.__main__ import BCSBot, setup
    from tle.util import codeforces_common as common
    from tle.util.db import bcs_db_conn, league_db, vjudge_db, xp_db

    setup()
    guild = int(os.environ["GUILD_ID"])
    uid = guild + 1
    async with BCSBot(guild) as bot:
        await bot.setup_hook()
        try:
            roots = bot.tree.get_commands(guild=bot.target)
            assert len(roots) == 37 and bot.intents.value == 3
            common.user_db.set_handle(uid, guild, "tester")
            assert common.user_db.get_handle(uid, guild) == "tester"
            print("PASS  Offline bot startup, 37 guild commands, intent mask 3 and SQLite")

            from tle.cogs.bcs import get_leaderboard_image
            from tle.cogs.handles import get_gudgitters_image

            for render in (get_leaderboard_image, get_gudgitters_image):
                file = render([(1, "Tester", "Sample", 1500, 50)])
                try:
                    with Image.open(file.fp) as image:
                        assert image.format == "PNG"
                        image.load()
                        assert image.convert("RGB").getcolors(maxcolors=1) is None
                        print(f"PASS  {file.filename} {image.width}x{image.height}")
                finally:
                    file.close()

            assert bcs_db_conn.client.project == "demo-bcs-staging"
            await xp_db.add_user(uid, 20)
            assert await xp_db.get_level(uid) == 20
            await vjudge_db.add_vjudge_user(uid, "tester")
            assert await vjudge_db.get_vjudge_user(uid) == (uid, "tester")
            await league_db.add_contestant(uid, "Tester", "tester", "tester", "Sample", 1500)
            if not await league_db.get_current_season("BPL"):
                await league_db.start_new_league("BPL", 1)
            print("PASS  Firestore emulator, XP, VJudge and league setup")

            # Seed an earlier result. A correction must replace it and invalidate the cache.
            await league_db.replace_contest(42, "CodeForces", "Fixture", "https://example.org",
                                            [(uid, 1, 30)])
            assert await league_db.get_season_results(1, "BPL") == [(uid, 30, 1)]
            bcs = bot.get_cog("BCS")
            member = SimpleNamespace(id=uid)
            ctx = SimpleNamespace(author=member, guild=SimpleNamespace(
                id=guild, get_member=lambda asked: member if asked == uid else None))
            party = SimpleNamespace(ghost=False, participantType="CONTESTANT",
                                    members=[SimpleNamespace(handle="tester")])
            standings = (SimpleNamespace(phase="FINISHED"), [], [SimpleNamespace(party=party)])
            with patch.object(common.cf.contest, "standings", AsyncMock(return_value=standings)) as fetch:
                for _ in range(2):
                    await bcs.record_contest(ctx, 42, "Fixture", prizes=True)
                fetch.assert_awaited_once()
            assert await league_db.get_season_results(1, "BPL") == [(uid, 300, 1)]
            payout, = bcs.requests.pending(0)
            assert payout["reference"] == "cf:42" and payout["status"] == "pending"
            assert json.loads(payout["awards"]) == [[uid, 30]]
            print("PASS  Contest correction and retry, one league result and one unpaid request")
        finally:
            await common.cf._session.close()
            common.user_db.close()
            common.cache2.conn.conn.close()


if __name__ == "__main__":
    asyncio.run(smoke())
