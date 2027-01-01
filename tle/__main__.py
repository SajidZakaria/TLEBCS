import argparse
import logging
import os
import discord
from logging.handlers import TimedRotatingFileHandler
from os import environ
from pathlib import Path

import seaborn as sns
from discord.ext import commands
from matplotlib import pyplot as plt

from tle import constants
from tle.util import codeforces_common as cf_common
from tle.util import discord_common, font_downloader


def setup():
    # Make required directories.
    for path in constants.ALL_DIRS:
        os.makedirs(path, exist_ok=True)

    # logging to console and file on daily interval
    logging.basicConfig(format='{asctime}:{levelname}:{name}:{message}', style='{',
                        datefmt='%d-%m-%Y %H:%M:%S', level=logging.INFO,
                        handlers=[logging.StreamHandler(),
                                  TimedRotatingFileHandler(constants.LOG_FILE_PATH, when='D',
                                                           backupCount=3, utc=True)])

    # matplotlib and seaborn
    plt.rcParams['figure.figsize'] = 7.0, 3.5
    sns.set()
    options = {
        'axes.edgecolor': '#A0A0C5',
        'axes.spines.top': False,
        'axes.spines.right': False,
    }
    sns.set_style('darkgrid', options)

    # Download fonts if necessary
    font_downloader.maybe_download()


class BCSBot(commands.Bot):
    def __init__(self, guild_id, *, nodb=False, sync=False):
        super().__init__(command_prefix=(), help_command=None,
                         intents=discord.Intents(guilds=True, members=True),
                         allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        self.target = discord.Object(id=guild_id)
        self.nodb = nodb
        self.sync = sync
        self.add_check(self.in_guild)
        self.before_invoke(self.acknowledge)
        self.tree.on_error = self.tree_error

    async def in_guild(self, ctx):
        if ctx.interaction is None or ctx.guild is None or ctx.guild.id != self.target.id:
            raise commands.NoPrivateMessage()
        return True

    async def acknowledge(self, ctx):
        await ctx.defer(ephemeral=ctx.command.qualified_name in {
            "help", "bcs gift", "bcs giftcc", "bcs giftssc", "bcs pending",
            "bcs settle", "bcs claim", "bcs reopen", "bcs contest_update", "league new",
        })

    async def on_command_error(self, ctx, error):
        await discord_common.bot_error_handler(ctx, error)

    async def tree_error(self, interaction, error):
        logging.error("Interaction failed (%s)", type(error).__name__)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send("Cannot run this command. Check permissions and options.", ephemeral=True)

    async def load_commands(self):
        for path in sorted(Path(__file__).with_name("cogs").glob("*.py")):
            if path.stem != "starboard":
                await self.load_extension(f"tle.cogs.{path.stem}")

        # discord.py does not register text aliases on the application command tree.
        for command in self.walk_commands():
            for alias in command.aliases:
                alternate = command.app_command.copy()
                alternate.name = alias
                if command.parent:
                    command.parent.app_command.add_command(alternate)
                else:
                    self.tree.add_command(alternate)
        self.tree.copy_global_to(guild=self.target)
        self.tree.clear_commands(guild=None)

    async def setup_hook(self):
        await self.load_commands()
        await cf_common.initialize(self.nodb)
        if self.sync:
            await self.tree.sync(guild=self.target)

    async def on_ready(self):
        # Rating updates are stored before dispatch and cannot be replayed.
        # Start polling only once the guild and the listeners are available.
        guild = self.get_guild(self.target.id)
        if guild and not guild.unavailable:
            await cf_common.start_caches()
        await discord_common.presence(self)

    async def on_guild_available(self, guild):
        # Discord can mark a guild unavailable at READY and restore it later.
        if guild.id == self.target.id and self.is_ready():
            await cf_common.start_caches()

    async def on_guild_join(self, guild):
        await self.on_guild_available(guild)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--nodb', action='store_true')
    parser.add_argument('--sync-guild-commands', action='store_true')
    args = parser.parse_args()

    token = environ.get('BOT_TOKEN')
    if not token:
        logging.error('Token required')
        return

    allow_self_register = environ.get('ALLOW_DUEL_SELF_REGISTER')
    if allow_self_register:
        constants.ALLOW_DUEL_SELF_REGISTER = allow_self_register.lower() in ('1', 'true', 'yes', 'on')

    setup()
    
    bot = BCSBot(int(environ["GUILD_ID"]), nodb=args.nodb, sync=args.sync_guild_commands)
    bot.run(token, log_handler=None)


if __name__ == '__main__':
    main()
