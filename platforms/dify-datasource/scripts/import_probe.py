"""Import the plugin's two modules against the real SDKs, and nothing more.

The plugin's own unit checks stub `dify_plugin` and `zenrows` so they run with
nothing installed. That leaves exactly one thing unproven: that the names the
modules import actually exist in the packages `requirements.txt` resolves to.
A base class renamed upstream, or a symbol that moved, would pass every stub
and fail on the first run inside Dify.

This loads each module by path with both SDKs installed, which is enough to
execute every top-level import and build both classes. It calls no API and
needs no credential.

    python scripts/import_probe.py <plugin directory>
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MODULES = ("datasources/crawl.py", "provider/zenrows_datasource.py")


def load(plugin: Path, relative: str):
    spec = importlib.util.spec_from_file_location(relative.replace("/", "."), plugin / relative)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{relative} is not loadable as a module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    plugin = Path(argv[1]).resolve()
    sys.path.insert(0, str(plugin))

    loaded = {relative: load(plugin, relative) for relative in MODULES}
    for relative in MODULES:
        print(f"imported {relative}")

    crawl = loaded["datasources/crawl.py"]
    provider = loaded["provider/zenrows_datasource.py"]

    # Subclassing is what would break on an upstream rename, and it happens at
    # class-creation time, so reading the names is enough to have proved it.
    from dify_plugin.interfaces.datasource import DatasourceProvider
    from dify_plugin.interfaces.datasource.website import WebsiteCrawlDatasource

    for cls, base in [
        (crawl.ZenrowsCrawlDatasource, WebsiteCrawlDatasource),
        (provider.ZenrowsDatasourceProvider, DatasourceProvider),
    ]:
        if not issubclass(cls, base):
            raise RuntimeError(f"{cls.__name__} no longer subclasses {base.__name__}")
        print(f"{cls.__name__} subclasses {base.__name__}")

    # The outcome table is keyed on the SDK's own enum members, so an enum the
    # SDK renamed would leave it short rather than raise.
    if len(crawl.TERMINAL_OUTCOMES) != 6:
        raise RuntimeError(
            f"the outcome table has {len(crawl.TERMINAL_OUTCOMES)} entries, expected 6"
        )
    print(f"outcome table keyed on {len(crawl.TERMINAL_OUTCOMES)} SDK enum pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
