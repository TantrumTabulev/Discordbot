"""Entry point for the Discord game registry bot."""

import logging

import discord
from discord.ext import commands

from config import Config
from database import Database

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("game_registry")


class GameRegistryBot(commands.Bot):
    def __init__(self, config: Config):
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.config = config
        self.db = Database(config.database_path)
        self.tree.on_error = self.on_app_command_error

    async def on_app_command_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.error("Application command failed", exc_info=error)
        message = "Something went wrong while handling that command. Please try again."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            log.exception("Could not send application command error response")

    async def setup_hook(self) -> None:
        await self.db.open()
        await self.load_extension("cogs.games")
        if self.config.guild_id:
            guild = discord.Object(id=self.config.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Synced commands to development guild %s", self.config.guild_id)
        else:
            await self.tree.sync()
            log.info("Synced global application commands")

    async def close(self) -> None:
        await self.db.close()
        await super().close()


def main() -> None:
    config = Config.from_env()
    bot = GameRegistryBot(config)
    bot.run(config.token, log_handler=None)


if __name__ == "__main__":
    main()
