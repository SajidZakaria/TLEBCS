import os
import subprocess
import time
import textwrap

from discord.ext import commands

from tle import constants
from tle.util.codeforces_common import pretty_time_format

RESTART = 42


# Adapted from numpy sources.
# https://github.com/numpy/numpy/blob/master/setup.py#L64-85
def git_history():
    def _minimal_ext_cmd(cmd):
        # construct minimal environment
        env = {}
        for k in ['SYSTEMROOT', 'PATH']:
            v = os.environ.get(k)
            if v is not None:
                env[k] = v
        # LANGUAGE is used on win32
        env['LANGUAGE'] = 'C'
        env['LANG'] = 'C'
        env['LC_ALL'] = 'C'
        out = subprocess.Popen(cmd, stdout = subprocess.PIPE, env=env).communicate()[0]
        return out
    try:
        out = _minimal_ext_cmd(['git', 'rev-parse', '--abbrev-ref', 'HEAD'])
        branch = out.strip().decode('ascii')
        out = _minimal_ext_cmd(['git', 'log', '--oneline', '-5'])
        history = out.strip().decode('ascii')
        return (
            'Branch:\n' +
            textwrap.indent(branch, '  ') +
            '\nCommits:\n' +
            textwrap.indent(history, '  ')
        )
    except OSError:
        return "Fetching git info failed"


class Meta(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.start_time = time.time()

    @commands.hybrid_command(brief="List commands or show details for a command or group")
    async def help(self, ctx, command: str = ""):
        target = self.bot.get_command(command.strip().lstrip("/")) if command else self.bot
        if not target:
            raise commands.BadArgument("Unknown command. Try /help.")
        if isinstance(target, commands.GroupMixin):
            names = sorted("/" + c.qualified_name for c in target.commands)
            text = "Choose a command or group with /help command.\n" + ", ".join(names)
        else:
            params = " ".join(p.name if p.required else f"[{p.name}]"
                              for p in target.app_command.parameters)
            text = f"/{target.qualified_name} {params}\n{target.help or target.brief or ''}"
            if target.usage:
                text += f"\nUsage: {target.usage}"
            if target.aliases:
                text += "\nAliases: " + ", ".join(target.aliases)
            text += "\nFor lists, separate entries with spaces and quote multi-word entries."
        await ctx.send(text[:2000], ephemeral=True)

    @commands.hybrid_group(brief='Bot control', invoke_without_command=True)
    async def meta(self, ctx):
        """Command the bot or get information about the bot."""
        await ctx.send_help(ctx.command)

    @meta.command(brief='Restarts TLE')
    @commands.has_role(constants.TLE_ADMIN)
    async def restart(self, ctx):
        """Restarts the bot."""
        # Really, we just exit with a special code
        # the magic is handled elsewhere
        await ctx.send('Restarting...')
        os._exit(RESTART)

    @meta.command(brief='Kill TLE')
    @commands.has_role(constants.TLE_ADMIN)
    async def kill(self, ctx):
        """Restarts the bot."""
        await ctx.send('Dying...')
        os._exit(0)

    @meta.command(brief='Is TLE up?')
    async def ping(self, ctx):
        """Replies to a ping."""
        start = time.perf_counter()
        message = await ctx.send(':ping_pong: Pong!')
        end = time.perf_counter()
        duration = (end - start) * 1000
        await message.edit(content=f'REST API latency: {int(duration)}ms\n'
                                   f'Gateway API latency: {int(self.bot.latency * 1000)}ms')

    @commands.hybrid_command(brief='Show the BCS privacy policy')
    async def privacy(self, ctx):
        """Replies with a link to the BCS privacy policy."""
        await ctx.send('BCS privacy policy: <https://therealbcs.com/privacy>\n'
                       'It explains what data the bot stores, why, and how to have it deleted.')

    @meta.command(brief='Get git information')
    async def git(self, ctx):
        """Replies with git information."""
        await ctx.send('```yaml\n' + git_history() + '```')

    @meta.command(brief='Prints bot uptime')
    async def uptime(self, ctx):
        """Replies with how long TLE has been up."""
        await ctx.send('TLE has been running for ' +
                       pretty_time_format(time.time() - self.start_time))

    @meta.command(brief='Print bot guilds')
    @commands.has_role(constants.TLE_ADMIN)
    async def guilds(self, ctx):
        "Replies with info on the bot's guilds"
        msg = [f'Guild ID: {guild.id} | Name: {guild.name} | Owner: {guild.owner_id} | Icon: {guild.icon}'
                for guild in self.bot.guilds]
        await ctx.send('```' + '\n'.join(msg) + '```')


async def setup(bot):
    await bot.add_cog(Meta(bot))
