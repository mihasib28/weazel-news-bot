"""Entry point: python bot.py"""
import logging
import sys

import discord

from weazel.client import WeazelBot
from weazel.config import ConfigError, load_config, setup_logging


def main() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        sys.exit(f"Configuration error: {exc}")
    setup_logging(config.log_dir)
    try:
        WeazelBot(config).run(config.token, log_handler=None)
    except discord.LoginFailure:
        logging.getLogger("weazel").critical("Discord rejected DISCORD_TOKEN.")
        sys.exit(1)


if __name__ == "__main__":
    main()
