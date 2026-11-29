---
name: connect-mcp
description: Guide users through adding, signing in to, testing, or troubleshooting an MCP server in Coco's Connections settings.
---

# Connect an MCP server to Coco

Start in **Settings → Connections**. Tailor the answer to the named service and the step the user has reached.

- **Already listed under Your connections?** Use that row. Hover over it or focus its buttons with the keyboard to reveal actions such as **Test connection**, **Sign in**, and **Enable**.
- **Listed under Available connections?** Choose **Connect** next to the service. For example, Figma has a preset. Coco saves the entry, tests it, and starts browser sign-in if required.
- **Custom server?** Open **Custom connection → Setup form** below the catalog. Use the provider's setup instructions or the user's existing MCP client configuration to give the exact field values. If the server is ambiguous, ask for its documentation link or a configuration snippet with secrets removed.

## Fill in the custom form

Choose a unique **Name** using letters, numbers, hyphens, or underscores. Coco reserves `browser`.

| What the provider supplies | What to enter |
| --- | --- |
| An MCP endpoint (`url`) | Select **Streamable HTTP** and paste the MCP endpoint into **Server URL**. |
| A launch command (`command` and `args`) | Select **Local command (stdio)**. Put the executable alone in **Executable** and its arguments in **Arguments (JSON array)**, one string per argument. Use `[]` for none. If Coco cannot find the executable, use its absolute path. |

Choose **Add connection** to save. For a server that also needs headers or environment variables, use **Edit JSON**, merge its entry into the existing `mcpServers` object, and choose **Save connections**. Use `${ENV_VAR}` for secrets available to the Coco process. Keep credentials out of chat.

For local app integrations, explain any plugin, helper process, or open-project requirement documented by that server. A bridge's internal proxy address and the endpoint Coco connects to can be different.

## Verify and troubleshoot

1. In **Your connections**, choose **Test connection**. If the row says **Sign in required**, choose **Sign in**, finish authorization in the browser, then test again. If the browser cannot return to Coco, expand **Having trouble returning to Coco?** when offered, paste the final localhost URL into **Authorization callback URL** inside Coco, and choose **Complete sign-in**.
2. If testing is disabled, check for a pending sign-in, a disabled connection, or unsaved JSON changes. If the provider declines client registration, explain the displayed error and its suggested next step.
3. Select **Connected · N tools** to inspect the tools. Changes apply on the next chat request. Suggest a read-only first request grounded in a listed tool, such as asking for the name of the open project. For editing requests, check that the server exposes the needed action and the user's account has permission.
