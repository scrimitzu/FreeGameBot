"""Store sources.

To add a store: create a module here with a function `fetch(config) -> list[FreeGame]`
that returns only *free-to-keep* offers, then add it to SOURCES below.
Modules are imported lazily so a store's optional dependencies (e.g. Playwright
for Amazon and Humble) are only needed when that store is enabled.
"""
import importlib

# name used in the ENABLED_SOURCES setting -> module in this package
SOURCE_MODULES = {
    "epic": "epic",
    "steam": "steam",
    "gog": "gog",
    "ubisoft": "ubisoft",
    "humble": "humble",     # needs Playwright
    "amazon": "amazon",     # needs Playwright
    "itch": "itch",         # daily digest, not per-game posts
    "moddb": "moddb",       # daily digest of notable mods
}
DIGEST_SOURCES = {"itch", "moddb"}
BROWSER_SOURCES = {"humble", "amazon"}


def get_fetch(name: str):
    mod = SOURCE_MODULES.get(name)
    if not mod:
        return None
    return importlib.import_module(f"{__name__}.{mod}").fetch
