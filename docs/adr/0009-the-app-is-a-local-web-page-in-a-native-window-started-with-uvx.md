# The desktop app is a local Python web page in a native window, started with uvx

The desktop app of ADR-0007 is a Python web app that serves its own page on 127.0.0.1 and shows it in a native window through pywebview, which on Windows uses the WebView2 engine Windows already has. It is installed and started like the plugin's engine, `uvx --from "inventory-lens[app]==<version>" inventory-lens-app`, and on Windows it offers to add a Start-menu shortcut that runs that command, creating it only when the Analyst agrees. Its window library is in an optional `app` extra, so the engine and the plugin never install it; its web server, Starlette on uvicorn, already comes with the MCP SDK. The server listens on 127.0.0.1 only, on a port the system picks, and serves only its own page, with a token made new at each launch and checks on `Host` and `Origin`, so no other computer, and no web page in the Analyst's browser, can reach it. Its screens are in English or Vietnamese, chosen in the app; the chat follows the Analyst's language. We chose this because one language, Python, then holds the engine and the app, which reads the engine's modules directly, and uv already gives every Analyst the right Python and the right version without an installer.

## Considered Options

- Electron or Tauri around the same page: a more familiar desktop shell, but a second language and toolchain, a separate process to talk to the engine, and a much larger download.
- The page in the Analyst's own browser, with no window library: nothing more to install, but the app would live in a browser tab among others, and could not show a native folder dialog.
- A Windows installer (MSI or MSIX): the usual way to install, but signing and publishing cost money and time now; a free route, such as the Microsoft Store, is for later.

## Consequences

- Like the Weekly Check's scheduled task, the shortcut pins the version the Analyst agreed from, so after an update it must be created again to start the newer version. The app does not yet notice a shortcut that pins an older version.
- uvx's console window stays open, minimized, while the app runs; closing it closes the app.
- The packaging tests start the app from the wheel without a window on Linux, macOS and Windows; the window itself is not tested in CI.
- The Vietnamese screens keep Analyst, Workspace, Field Mapping, Look-back Window, Lifecycle Class, Data Source, Data Landscape (and so the Data Landscape Summary), New and Obsolete in English. A Workspace's step reached is translated from the step codes the engine returns beside its English text (`step_reached_code`, #101); a code the app does not know shows the engine's English text. Other things the engine reports in its own words stay English there.
- On Windows the app refuses pywebview's fallback to the old Internet Explorer engine, so a computer without WebView2 cannot show it.
- The chat's agent loop starts the engine as a child process over stdio, with the official MCP client, the way the plugin's host does, but for the Workspace's vendor (`python -m inventory_lens.app.engine_process --vendor <vendor>`; the plugin's `inventory-lens-mcp` is unchanged). Stopping a reply ends that process, even in the middle of a tool call, and the Workspace's lock is released with it; the next message starts it again. The page's own engine calls, such as asking for the notice from the setup card, run in-process and append nothing to `llm_log.jsonl`, because nothing they return goes to an LLM.
- LiteLLM is in the `app` extra, at an exact version. The app sets it never to download its price list and never to read a `.env` file, and keeps its own dated price table for the cost it shows.
