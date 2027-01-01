import os
import time
import random
import asyncio
from google.cloud import firestore
from google.oauth2 import service_account
from functools import wraps

# The Firestore SDK uses anonymous credentials when connected to its emulator.
# Never load a service account for an emulator, including a misconfigured one.
if "FIRESTORE_EMULATOR_HOST" in os.environ:
    if not os.environ["FIRESTORE_EMULATOR_HOST"].strip():
        raise RuntimeError("FIRESTORE_EMULATOR_HOST must contain a host and port")
    client = firestore.AsyncClient(project="demo-bcs-staging")
else:
    cred = service_account.Credentials.from_service_account_file("therealbcs-firebase.json")
    client = firestore.AsyncClient(credentials=cred)


def ensure_firestore_connection(func):
    # A separate test write doesn't guarantee the next operation will succeed.
    # Bound the operation itself and propagate failures to the caller.
    @wraps(func)
    async def wrapper(*args, **kwargs):
        async with asyncio.timeout(60):
            return await func(*args, **kwargs)

    return wrapper


class LeagueDBConn:
    def __init__(self):
        self.leaderboard_cache = {}
        self.contestant_cache = None
        self.contest_cache = None

    async def set_cache_false(self, key: str):
        bot_cache_ref = client.collection("bot_cache")
        api_cache_ref = client.collection("api_cache")

        cache_doc = await bot_cache_ref.document(key).get()
        if cache_doc.exists:
            await bot_cache_ref.document(key).update({"cached": False})

        cache_doc = await api_cache_ref.document(key).get()
        if cache_doc.exists:
            await api_cache_ref.document(key).update({"cached": False})

    @ensure_firestore_connection
    async def add_contestant(
        self, contestant_id, name, cf_handle, vjudge_handle, university, cf_rating
    ):
        doc_ref = client.collection("league_contestants").document(str(contestant_id))
        await doc_ref.set(
            {
                "name": name,
                "cf_handle": cf_handle,
                "vjudge_handle": vjudge_handle,
                "university": university,
                "cf_rating": cf_rating,
            }
        )
        self.contestant_cache = None
        await self.set_cache_false("contestants")

    @ensure_firestore_connection
    async def add_contestants(self, contestants):
        batch = client.batch()
        # contestants -> name, cf_handle, vjudge_handle, university
        for (
            contestant_id,
            name,
            cf_handle,
            vjudge_handle,
            university,
            cf_rating,
        ) in contestants:
            doc_ref = client.collection("league_contestants").document(
                str(contestant_id)
            )
            batch.set(
                doc_ref,
                {
                    "name": name,
                    "cf_handle": cf_handle,
                    "vjudge_handle": vjudge_handle,
                    "university": university,
                    "cf_rating": cf_rating,
                },
            )
        await batch.commit()
        self.contestant_cache = None
        await self.set_cache_false("contestants")

    @ensure_firestore_connection
    async def get_contestant(self, contestant_id):
        if self.dbfor == "BOT":
            cache_ref = client.collection("bot_cache")
        else:
            cache_ref = client.collection("api_cache")
        cache_doc = await cache_ref.document("contestants").get()
        if (
            cache_doc.exists
            and cache_doc.to_dict().get("cached", False)
            and self.contestant_cache
        ):
            print("Using cache for contestant")
            print(cache_doc.to_dict())
            if contestant_id not in self.contestant_cache:
                return None
            return self.contestant_cache[contestant_id]

        doc_ref = client.collection("league_contestants").document(str(contestant_id))
        doc = await doc_ref.get()

        return doc.to_dict() if doc.exists else None

    @ensure_firestore_connection
    async def get_contestants(self):
        if self.dbfor == "BOT":
            cache_ref = client.collection("bot_cache")
        else:
            cache_ref = client.collection("api_cache")
        cache_doc = await cache_ref.document("contestants").get()

        if (
            cache_doc.exists
            and cache_doc.to_dict().get("cached", False)
            and self.contestant_cache
        ):
            print("Using cache for contestants")
            return self.contestant_cache
        contestants_ref = client.collection("league_contestants")
        contestants = await contestants_ref.get()
        self.contestant_cache = {
            int(contestant.id): contestant.to_dict() for contestant in contestants
        }
        if cache_doc.exists:
            await cache_ref.document("contestants").update({"cached": True})
        else:
            await cache_ref.document("contestants").set({"cached": True})
        return self.contestant_cache

    @ensure_firestore_connection
    async def start_new_league(self, league_type, season):
        leagues_ref = client.collection("leagues")
        query = (
            leagues_ref.where("type", "==", league_type)
            .order_by("season", direction=firestore.Query.DESCENDING)
            .limit(1)
        )
        last_league = await query.get()

        batch = client.batch()
        now = int(time.time())
        if last_league:
            previous = last_league[0].to_dict()
            if previous["season"] + 1 != season:
                raise ValueError("Unexpected season")
            if previous.get("season_end_time") is None:
                batch.update(last_league[0].reference, {"season_end_time": now})
        batch.create(leagues_ref.document(f"{league_type}-{season}"), {
            "type": league_type, "season": season, "season_start_time": now,
            "season_end_time": None,
        })
        await batch.commit()

    @ensure_firestore_connection
    async def get_current_season(self, league_type):
        leagues_ref = client.collection("leagues")
        query = (
            leagues_ref.where("type", "==", league_type)
            .order_by("season", direction=firestore.Query.DESCENDING)
            .limit(1)
        )
        league = await query.get()
        if not league:
            return None
        league = league[0].to_dict()
        if league["season_end_time"] == None:
            league["season_end_time"] = int(time.time())
        return league

    @ensure_firestore_connection
    async def get_league(self, season, league_type):
        leagues_ref = client.collection("leagues")
        query = (
            leagues_ref.where("season", "==", season)
            .where("type", "==", league_type)
            .limit(1)
        )
        league = await query.get()
        return league[0].to_dict() if league else None

    @ensure_firestore_connection
    async def replace_contest(self, real_id, kind, name, url, scores):
        """Commit standings and contest together. Retain the original season on retries."""
        if not scores or len({uid for uid, _, _ in scores}) != len(scores):
            raise ValueError("Empty or duplicate contest results")
        contests = client.collection("contests")
        results = client.collection("contest_results")
        existing = await contests.where("contest_real_id", "==", real_id).where("type", "==", kind).get()
        if len(existing) > 1:
            raise ValueError("Duplicate contest records require staff review")
        batch = client.batch()
        timestamp = int(time.time())
        if existing:
            contest = existing[0].reference
            timestamp = existing[0].to_dict()["timestamp"]
            old = await results.where("contest_id", "==", int(contest.id)).get()
            for result in old:
                batch.delete(result.reference)
        else:
            contest = contests.document(str(random.randint(10**9, 10**10 - 1)))
        data = dict(contest_real_id=real_id, type=kind, name=name, url=url, timestamp=timestamp)
        if existing:
            batch.set(contest, data)
        else:
            batch.create(contest, data)
        for position, (uid, rank, points) in enumerate(scores, 1):
            batch.set(results.document(), dict(contestant_id=uid, contest_id=int(contest.id),
                       rank=rank, point=points, server_rank=position, timestamp=timestamp))
        for collection in ("bot_cache", "api_cache"):
            # Results can be corrected after the season closes.
            for cache in await client.collection(collection).get():
                if cache.id == "contests" or cache.id.startswith("BPLS"):
                    batch.update(cache.reference, {"cached": False})
        await batch.commit()
        self.contest_cache = None
        self.leaderboard_cache.clear()

    @ensure_firestore_connection
    async def get_season_results(self, season: int, league_type: str):
        if self.dbfor == "BOT":
            cache_ref = client.collection("bot_cache")
        else:
            cache_ref = client.collection("api_cache")
        league_key = f"{league_type}S{season:02}"
        cache_doc = await cache_ref.document(league_key).get()
        if (
            cache_doc.exists
            and cache_doc.to_dict().get("cached", False)
            and (season, league_type) in self.leaderboard_cache
        ):
            print("Using cache for leaderboard")
            return self.leaderboard_cache[(season, league_type)]

        leagues_ref = client.collection("leagues")
        query = (
            leagues_ref.where("season", "==", season)
            .where("type", "==", league_type)
            .limit(1)
        )
        league = await query.get()

        if not league:
            return []

        league_data = league[0].to_dict()
        start_time = league_data["season_start_time"]
        end_time = league_data.get("season_end_time", int(time.time()))

        if end_time == None:
            end_time = int(time.time())

        contest_results_ref = client.collection("contest_results")
        results = {}

        query = contest_results_ref.where("timestamp", ">=", start_time).where(
            "timestamp", "<=", end_time
        )
        batch_results = await query.get()

        if not batch_results:
            return []

        for result in batch_results:
            result_data = result.to_dict()
            contestant_id = int(result_data["contestant_id"])
            point = result_data["point"]

            results[contestant_id] = results.get(contestant_id, 0) + point

        league_contestants = await self.get_league_contestants()
        results = [
            (contestant_id, points)
            for contestant_id, points in results.items()
            if contestant_id in league_contestants
            and league_contestants[contestant_id].get("name", None)
            not in ["", "N/A", None]
        ]
        results.sort(key=lambda x: x[1], reverse=True)
        # assign rank enumerating from 1
        # if two players have the same points, they will have the same rank
        last_points = -1
        last_rank = 0
        for i, (contestant_id, points) in enumerate(results):
            if points != last_points:
                last_rank = i + 1
                last_points = points
            results[i] = (contestant_id, points, last_rank)

        # cache the leaderboard
        self.leaderboard_cache[(season, league_type)] = results
        if cache_doc.exists:
            await cache_ref.document(league_key).update({"cached": True})
        else:
            await cache_ref.document(league_key).set({"cached": True})

        return results

    @ensure_firestore_connection
    async def get_contestant_university(self, contestant_id):
        doc_ref = client.collection("league_contestants").document(str(contestant_id))
        doc = await doc_ref.get()
        return doc.get("university") if doc.exists else None

    @ensure_firestore_connection
    async def get_contestant_results(
        self, contestant_id, season=None, league_type="BPL"
    ):
        if not season:
            league = await self.get_current_season(league_type)
            if not league:
                return []
        else:
            league = await self.get_league(season, league_type)
            if not league:
                return []

        start_time = league["season_start_time"]
        end_time = league.get("season_end_time")
        if not end_time:
            end_time = int(time.time())

        contest_results_ref = client.collection("contest_results")
        query = (
            contest_results_ref.where("contestant_id", "==", contestant_id)
            .where("timestamp", ">=", start_time)
            .where("timestamp", "<=", end_time)
        )
        results = []

        batch_results = await query.get()

        for result in batch_results:
            result_data = result.to_dict()
            results.append(result_data)
        return results

    @ensure_firestore_connection
    async def get_league_contestants(self):
        # why is there no cache? I think we are mainly using the get_contestants method @Sajid?
        contestants_ref = client.collection("league_contestants")
        contestants = await contestants_ref.get()
        return {int(contestant.id): contestant.to_dict() for contestant in contestants}

    @ensure_firestore_connection
    async def get_contests(self):
        if self.dbfor == "BOT":
            cache_ref = client.collection("bot_cache")
        else:
            cache_ref = client.collection("api_cache")
        cache_doc = await cache_ref.document("contests").get()
        if (
            cache_doc.exists
            and cache_doc.to_dict().get("cached", False)
            and self.contest_cache
        ):
            print("Using cache for contests")
            return self.contest_cache
        contests_ref = client.collection("contests")
        contests = await contests_ref.get()
        contests = {int(contest.id): contest.to_dict() for contest in contests}
        self.contest_cache = contests
        if cache_doc.exists:
            await cache_ref.document("contests").update({"cached": True})
        else:
            await cache_ref.document("contests").set({"cached": True})
        return contests


class VjudgeDbConn:
    @ensure_firestore_connection
    async def add_vjudge_user(self, id, handle):
        doc_ref = client.collection("vjudge_users").document(str(id))
        await doc_ref.set({"handle": handle})

    @ensure_firestore_connection
    async def get_vjudge_user(self, id):
        doc_ref = client.collection("vjudge_users").document(str(id))
        doc = await doc_ref.get()
        return (id, doc.get("handle")) if doc.exists else None

    @ensure_firestore_connection
    async def get_vjudge_handle_from_id(self, id):
        doc_ref = client.collection("vjudge_users").document(str(id))
        doc = await doc_ref.get()
        return doc.get("handle") if doc.exists else None

    @ensure_firestore_connection
    async def get_all_vjudge_users(self):
        users_ref = client.collection("vjudge_users")
        users = await users_ref.get()
        return {int(user.id): user.to_dict()["handle"] for user in users}

    @ensure_firestore_connection
    async def get_id_from_vjudge_handle(self, handle):
        users_ref = client.collection("vjudge_users")
        query = users_ref.where("handle", "==", handle).limit(1)
        user = await query.get()
        return int(user[0].id) if user else None

    @ensure_firestore_connection
    async def remove_vjudge_user(self, id):
        doc_ref = client.collection("vjudge_users").document(str(id))
        await doc_ref.delete()


class XPDbConn:
    @ensure_firestore_connection
    async def add_user(self, id, level):
        doc_ref = client.collection("xp_users").document(str(id))
        await doc_ref.set({"level": level})

    @ensure_firestore_connection
    async def get_level(self, id):
        doc_ref = client.collection("xp_users").document(str(id))
        doc = await doc_ref.get()
        return doc.get("level") if doc.exists else 1

    @ensure_firestore_connection
    async def get_all_users(self):
        users_ref = client.collection("xp_users")
        users = await users_ref.get()
        return [(int(user.id), user.to_dict()["level"]) for user in users]


class CFDBConn:
    def __init__(self):
        self.contest_standings_cache = {}

    @ensure_firestore_connection
    async def get_contest_standings(self, contestId: int):
        if (
            contestId in self.contest_standings_cache
            and self.contest_standings_cache[contestId]
        ):
            print("Using cache for contest standings")
            return self.contest_standings_cache[contestId]
        doc_ref = client.collection("cf_standings").document(str(contestId))
        doc = await doc_ref.get()
        standing = doc.to_dict() if doc.exists else None
        if standing:
            self.contest_standings_cache[contestId] = standing
        return standing

    @ensure_firestore_connection
    async def save_contest_standings(self, contestId: int, standings: list):
        doc_ref = client.collection("cf_standings").document(str(contestId))
        await doc_ref.set(standings)
        self.contest_standings_cache[contestId] = standings


class CheatersDBConn:
    @ensure_firestore_connection
    async def add_cheater(
        self, name, university, cf_id, contest_title, contest_link, reason
    ):
        doc_ref = client.collection("cheaters").document()
        await doc_ref.set(
            {
                "cf_id": cf_id,
                "name": name,
                "university": university,
                "contest_title": contest_title,
                "contest_link": contest_link,
                "reason": reason,
                "timestamp": int(time.time()),
            }
        )

    @ensure_firestore_connection
    async def get_all_cheaters(self):
        cheaters_ref = client.collection("cheaters")
        cheaters = await cheaters_ref.get()
        return [cheater.to_dict() for cheater in cheaters]

    @ensure_firestore_connection
    async def get_cheating_history(self, cf_id):
        cheaters_ref = client.collection("cheaters")
        query = cheaters_ref.where("cf_id", "==", cf_id)
        cheaters = await query.get()
        return [cheater.to_dict() for cheater in cheaters]

    @ensure_firestore_connection
    async def apologize(self, cf_id):
        cheaters_ref = client.collection("cheaters")
        query = cheaters_ref.where("cf_id", "==", cf_id)
        cheaters = await query.get()
        # add has_apologized field to true for all reports
        batch = client.batch()
        for cheater in cheaters:
            batch.update(cheater.reference, {"has_apologized": True})
        await batch.commit()




async def main():
    print("Firestore connection established.")
    league_db = LeagueDBConn()
    results = await league_db.get_season_results(1, "BPL")
    contestants = await league_db.get_league_contestants()
    # contestant_id, SUM(point) tuples
    # sort by points

    # get the ranklist
    ranklist = []
    for i, (contestant_id, points) in enumerate(results):
        ranklist.append((contestant_id, points, i + 1))

    # get the role of each contestant
    rolelist = []
    memberlist = []

    leaderboard_ranklist = []
    for contestant_id, points, _ in ranklist:
        if contestant_id not in contestants:
            print("missing:", contestant_id)
            continue
        # get or None
        uni = contestants[contestant_id].get("university", None)
        name = contestants[contestant_id].get("name", None)
        cf_handle = contestants[contestant_id].get("cf_handle", None)
        vjudge_handle = contestants[contestant_id].get("vjudge_handle", None)

        rank = len(leaderboard_ranklist) + 1
        leaderboard_ranklist.append((name, rank, points, cf_handle, vjudge_handle, uni))

    for i in range(20):
        print(leaderboard_ranklist[i])


if __name__ == "__main__":
    asyncio.run(main())
