# FreeLLMAPI and coding-agent setup

## What FreeLLMAPI does

FreeLLMAPI is a local API gateway/router, not an AI model and not a universal switch for every chat app. Each coding client must explicitly support a compatible API and be configured for it. The upstream project documents separate setup paths for Cline, Claude Code, and the Codex CLI; those do not automatically configure Claude Desktop or a hosted Codex conversation. See the [supported-agent setup guide](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/clients/02-supported-agents.md).

The desktop gateway normally listens on `127.0.0.1:31415`. OpenAI-compatible clients use `http://127.0.0.1:31415/v1`; Claude Code uses the server root `http://127.0.0.1:31415` because it adds the Anthropic Messages path itself. Use the **unified API key** from the FreeLLMAPI desktop app, entered only into the local client's secret field/configuration. Never put it in this repository, a prompt, or this chat.

## Client compatibility

| Client | Can FreeLLMAPI supply its model? | Notes |
|---|---|---|
| Cline VS Code extension | Yes | Uses the OpenAI-compatible API. This is the best first target when Cline is already installed. The upstream setup generator is `setup-cline`. |
| Claude Code CLI | Yes | Uses the Anthropic-compatible endpoint. The upstream generator is `setup-claude`; this is **not** the Claude Desktop app. |
| Codex CLI | Yes, with its own provider setup | Uses the Responses-compatible route and a separate CLI configuration. |
| Claude Desktop | Yes, in its third-party Gateway inference mode | Use the bare origin `http://127.0.0.1:31415` (no `/v1`), the FreeLLMAPI unified key, and Bearer auth. Claude Desktop discovers Claude-family model aliases and sends Anthropic Messages requests. |
| Hosted Codex/ChatGPT conversation | Not as a replacement for the host's model | A local provider setting or CLI config does not change the model serving the current hosted/Agent Host session. A separate MCP/tool integration, if supported and configured, is a different feature and does not replace that model. |
| Other editors/agents | Only if they support OpenAI-compatible or Anthropic-compatible endpoints | Configure each client separately; do not assume one setting applies globally. |

## Configuration and key handling

The FreeLLMAPI project provides generators such as `npx freellmapi setup-cline`, `setup-claude`, and `setup-codex`. Its documentation also supports `--dry-run` for preview and says generators back up/merge existing client config. Follow the [official generator guide](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/cli/01-generators.md) for the installed version.

- Do not pass a real API key in a chat prompt, commit, Markdown file, or source file.
- Prefer a client's local secret field or the FreeLLMAPI desktop app's client-specific Connect action when available.
- If using a generator that accepts the key as an argument, enter it only in a local terminal and avoid saving the command in shell history or a reusable script. Do not paste the key here.
- Keep project-level `.clineignore` and AI rules in place so generated account/session data is not loaded as source context.

## Reliability expectations

FreeLLMAPI can route/fail over among configured upstream providers, but **no free-tier setup can guarantee it never pauses**. Provider quotas, expired/missing keys, network access, model outages, and unsupported tool-calling features can still stop or degrade a request. To troubleshoot, check the desktop dashboard's provider keys, model catalog, fallback chain, and logs. A healthy local `/health` endpoint proves only that the gateway process is alive; it does not prove a provider key works or that a model can answer.

Claude Desktop's Gateway **Test connection** performs model discovery and then a tiny inference request (one output token) using a Claude Haiku alias. A `client disconnected mid-attempt` log means the request reached the selected upstream model but Claude Desktop cancelled it before a response arrived; it is not the same as a bad URL or a 401 key error. FreeLLMAPI's guidance is to inspect the `/logs` page for the routed model and latency, then map the Haiku alias to a faster model in **Keys → Claude model mapping**. If the only active model is a local Ollama model and it is slow to cold-start, model discovery can succeed while the inference test still times out. [Official Claude Desktop gateway guide](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/clients/01-agent-clients.md).

An unauthenticated `GET /v1/models` returning `401` is expected for a protected gateway; use an authorized client to verify the catalog. Never remove authentication just to make discovery work.

### `400 ... does not support thinking` with a local Ollama model

This is different from a bad gateway URL/key and from a timeout: the request reached the local Ollama model, but included a thinking/reasoning setting that this model does not accept. In Claude Desktop, open the model menu next to the send button and turn off **Thinking**/**Extended** (under **Effort** for models that have an effort menu). Some Claude model aliases may keep thinking on; use an alias/model whose thinking setting can be disabled. The gateway URL and key do not need to be changed for this error.

On the machine checked on 2026-12-07, FreeLLMAPI's active fallback chain contained only the two local Qwen 2.5 models. The configured Google AI Studio and OpenRouter providers were disabled in the dashboard, so they could not serve as fallback routes; the error's “models skipped: no key configured” means the other catalog providers are not currently eligible. Enable another provider only if you intend to route requests through it (OpenRouter may use account credits). Do not mark a non-reasoning Qwen 2.5 model as thinking-capable just to suppress the error.

If the same 400 happens during **Test connection** before sending a chat, disabling thinking in the chat model menu may not affect that probe. Check the FreeLLMAPI Logs page and the Anthropic family mapping; a route that supports the probe's thinking mode is needed, or this is a client/gateway compatibility issue to report with the FreeLLMAPI and Claude Desktop versions. Do not include API keys in a report.

## State observed on this machine (2026-12-07)

- FreeLLMAPI Desktop was updated from `0.16.30.0` to `0.16.67.0` and is listening on `127.0.0.1:31415`; `/health` returned HTTP 200. The same gateway returns HTTP 401 for `/v1/models` without credentials, which is consistent with protected API access and does not by itself indicate a broken server.
- After the update, the dashboard showed only one active model in the fallback chain: local Ollama `qwen2.5:7b-instruct-q4_K_M`. The FreeLLMAPI Logs page recorded two `client disconnected mid-attempt` events for this upstream during Claude Desktop's tiny test requests. This points to an inference timeout/cancellation after reaching the local model, not a bad base URL or gateway auth scheme. No API key value is recorded here.
- VS Code `1.149.0` has Cline `4.1.28` and `OAI Compatible Provider for Copilot` `0.4.2` installed. No FreeLLMAPI-specific VS Code extension or Claude Code CLI was detected. No explicit `oaicopilot.baseUrl`/`oaicopilot.models` entry was found in the VS Code user settings file inspected; other extension-managed state was not inspected.
- The running `claude.exe` processes belong to Claude Desktop; `claude` CLI was not available on PATH. Claude Desktop Gateway mode is supported separately from Claude Code CLI.
- The FreeLLMAPI Desktop updater completed; the current version observed is `0.16.67.0`. See the [official releases](https://github.com/tashfeenahmed/freellmapi/releases) for later updates.
- The recurring `github-mcp-server` OAuth metadata error is a separate GitHub MCP authentication/discovery problem; FreeLLMAPI's inference API does not repair it.

These observations are time-specific and should be rechecked before a future setup. Do not record local API keys, account IDs, or provider credentials here.
