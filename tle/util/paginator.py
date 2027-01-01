import discord


def chunkify(sequence, chunk_size):
    return [sequence[i:i + chunk_size] for i in range(0, len(sequence), chunk_size)]


class PaginatorError(Exception):
    pass


class NoPagesError(PaginatorError):
    pass


class Pages(discord.ui.View):
    def __init__(self, pages, timeout):
        super().__init__(timeout=timeout)
        self.pages = pages
        self.index = 0
        self.message = None

    async def show(self, interaction, index):
        self.index = min(max(0, index), len(self.pages) - 1)
        content, embed = self.pages[self.index]
        await interaction.response.edit_message(content=content, embed=embed, view=self)

    @discord.ui.button(label="First")
    async def first(self, interaction, button):
        await self.show(interaction, 0)

    @discord.ui.button(label="Previous")
    async def previous(self, interaction, button):
        await self.show(interaction, self.index - 1)

    @discord.ui.button(label="Next")
    async def next_page(self, interaction, button):
        await self.show(interaction, self.index + 1)

    @discord.ui.button(label="Last")
    async def last(self, interaction, button):
        await self.show(interaction, len(self.pages) - 1)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.NotFound:
                pass


async def paginate(bot, channel, pages, *, wait_time, set_pagenum_footers=False, delete_after=None):
    if not pages:
        raise NoPagesError()
    if len(pages) > 1 and set_pagenum_footers:
        for i, (_, embed) in enumerate(pages):
            embed.set_footer(text=f'Page {i + 1} / {len(pages)}')
    content, embed = pages[0]
    view = Pages(pages, wait_time) if len(pages) > 1 else None
    message = await channel.send(content, embed=embed, view=view, delete_after=delete_after)
    if view:
        view.message = message
