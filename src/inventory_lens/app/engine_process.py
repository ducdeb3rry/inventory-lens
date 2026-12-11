"""The engine as the app's chat starts it: an MCP server over stdio, for the Workspace's LLM
vendor, so that its notice names that vendor (notice.py).

The app runs `python -m inventory_lens.app.engine_process --vendor <vendor>` with its own
Python. The plugin never runs this module: it starts `inventory-lens-mcp`, which takes no
vendor and is unchanged."""

from __future__ import annotations

import argparse

from inventory_lens.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m inventory_lens.app.engine_process",
        description="The Inventory Lens engine over stdio, for the app's chat.")
    parser.add_argument("--vendor", required=True,
                        help="the LLM vendor every tool result is sent to")
    arguments = parser.parse_args(argv)
    create_server(arguments.vendor).run()


if __name__ == "__main__":
    main()
