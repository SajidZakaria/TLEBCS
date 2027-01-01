from os import environ


async def update_channels(bot, rows):
    # Reuse the validated, descending leaderboard from the BCS scheduled job.
    for i, row in enumerate(list(rows.values())[:5], 1):
        channel = bot.get_channel(int(environ.get(f"TOP_CHANNEL_{i}") or 0))
        if channel:
            username = row["username"].split("#")[0]
            name = f"{i}. {username} - {row['points']} bytecoins"
            if channel.name != name:
                await channel.edit(name=name)


async def setup(bot):
    # No separate polling loop.
    pass
