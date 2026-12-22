# Connect a desktop agent to RWA Filer

Use `rwa-filer mcp` when you want to choose a file and investigate it entirely
in chat. Your desktop app starts the filer on your machine and talks to it over
standard input and output (**stdio**). To review a draft that is already open in
the browser, follow [Use the dashboard and chat together](#use-the-dashboard-and-chat-together).
In both workflows, validation runs locally and the tool results enter the agent's
model context.

## Choose the command and returns folder

Install uv and check that `uvx --version` works in a terminal. The filer needs
Python 3.13 or later. Choose an existing returns folder and use its absolute path
for `--root`. The examples use `C:/Reporting/Returns` on Windows. On macOS, for
example, use `/Users/analyst/Reporting/Returns`. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

**Using a checkout that contains the MCP command**, point `--from` at its
`packages/rwa-filer` directory. Replace both paths with yours.

```text
uvx --from "C:/src/rwa_calculator/packages/rwa-filer" rwa-filer mcp --root "C:/Reporting/Returns"
```

**Using a PyPI release that includes MCP**, the startup command is shorter.
You can check availability with `uvx rwa-filer mcp --help`. If it reports an
unknown command, use the checkout form above.

```text
uvx rwa-filer mcp --root "C:/Reporting/Returns"
```

The app examples below use the release form. To use the checkout in a JSON or
TOML example, prepend `"--from", "C:/src/rwa_calculator/packages/rwa-filer"`
to the `args` list. If the app cannot find `uvx`, set `command` to the full path
reported by `(Get-Command uvx).Source` in PowerShell or `command -v uvx` in a
macOS or Linux terminal.

## GitHub Copilot desktop app

1. Open **Customize → MCP** in the app sidebar and add a custom server.
2. Name the server `rwa-filer` and select **stdio**. Enter the startup command
   above. If the form separates command and arguments, enter `uvx` as the command
   and each remaining argument separately. A path with spaces is one argument.
3. Save the server and start a new **local** session. You can find the server
   under **Customize → Installed**. [GitHub Copilot app setup](https://docs.github.com/en/copilot/how-tos/github-copilot-app/customize-github-copilot-app#configuring-mcp-servers)

## Claude Desktop

Open Claude Desktop's local configuration file, `claude_desktop_config.json`.
On Windows it is in `%APPDATA%\Claude`. On macOS it is in
`~/Library/Application Support/Claude`, and on Linux it is in `~/.config/Claude`.
Add the `rwa-filer` entry to your
existing `mcpServers` object, or use this whole example for a new file.

```json
{
  "mcpServers": {
    "rwa-filer": {
      "command": "uvx",
      "args": ["rwa-filer", "mcp", "--root", "C:/Reporting/Returns"]
    }
  }
}
```

Save the file, fully quit Claude Desktop, then reopen it and start a chat.
[Claude Desktop local server setup](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

## Codex desktop app

Add the following table to your user configuration in `~/.codex/config.toml`
(`%USERPROFILE%\.codex\config.toml` on Windows). The desktop app and Codex CLI
share this file. Save it and start a new local thread. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.rwa-filer]
command = "uvx"
args = ["rwa-filer", "mcp", "--root", "C:/Reporting/Returns"]
```

## Check the connection

Ask **“Use rwa-filer to list the returns in my folder.”** The agent should call
`list_files` and show supported files and subdirectories under `--root`. Choose
a filename from the result and try **“Open March/draft.xbrl. What blocks filing,
and which reported cells caused the first failed rule?”** XBRL supplies its own
header. For a CSV or Parquet return, include the entity identifier, reference date
and reporting module. [Working with open returns](index.md#review-returns-through-an-agent)

## Use the dashboard and chat together

Start `uvx rwa-filer dash --mcp` and keep it running. For a checkout, use the
same `--from` path as above. On **Open a return**, expand **Connect agent** for
the server URL and `Authorization` header. Give this connection a distinct name,
`rwa-filer-dash`, so you can ask for the browser's working draft by name.

- In **GitHub Copilot**, add a custom server as above and choose **HTTP**
  (Streamable HTTP). Paste the displayed server URL. Add a header named
  `Authorization` and paste the full displayed value, including `Bearer `.
- In **Codex**, add the following table to your user `config.toml`. Replace the URL
  with the one displayed and the header value with the full value from
  **Connect agent**. [Codex HTTP settings](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.rwa-filer-dash]
url = "http://localhost:8765/mcp"
http_headers = { Authorization = "Bearer YOUR_SESSION_TOKEN" }
```

**Claude Desktop** uses a local stdio configuration for this workflow. Its
remote connectors originate from Anthropic's servers. To reach the dashboard
on your own machine, you can use the optional `mcp-proxy` bridge. Merge this
example into your Claude Desktop configuration. Use the displayed
URL and set `API_ACCESS_TOKEN` to the token portion after `Bearer `. Save and
fully restart Claude Desktop. [Claude connector networking](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp) · [mcp-proxy setup](https://github.com/sparfenyuk/mcp-proxy)

```json
{
  "mcpServers": {
    "rwa-filer-dash": {
      "command": "uvx",
      "args": ["mcp-proxy@0.15.1", "--transport=streamablehttp", "http://localhost:8765/mcp"],
      "env": { "API_ACCESS_TOKEN": "YOUR_SESSION_TOKEN" }
    }
  }
}
```

In the dashboard, select **Share with agent** when opening the file or share it
from **What was checked** on **Fix**. In a fresh chat, ask **“Use rwa-filer-dash to list shared
returns. What blocks the current draft?”** The agent should call `list_returns`.
Each dashboard launch issues a new agent credential. Keep it in your private
user configuration and update the connection when you restart the dashboard.
[Dashboard sharing guide](dash.md#connect-an-agent-to-the-open-dashboard)
