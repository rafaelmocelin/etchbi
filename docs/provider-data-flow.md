# Provider data flow

Self-hosted EtchBI does not report usage to EtchBI. This does not eliminate traffic to a configured model provider, or local application logs and stored records. An operator controls provider selection and should assess provider retention, region, access and subprocessors. Opper zero data retention is unverified; configuration or an API key alone does not establish it.

## When a model is called

Chat questions, the Configurator, building or changing a Report by conversation, **Update reading** and model checks send requests to the configured provider. The sample Report, file import, saved-query refresh, filters and period changes do not. The operator's provider account is charged, and EtchBI sets no spending cap.

## Files and managed sessions

- The [managed workflow](../deploy/claude-code-report.md) uses the model and tools already
  configured in that session. The offline viewer reads a selected or pasted snapshot locally.
  It sends no requests and writes no browser storage. Downloading the kit or viewer from a
  server makes an ordinary web request. Local files, clipboard history, browser extensions
  and the managed session remain subject to the organization's controls.
- Selecting a file for workspace preview uploads the file to the installation, including
  unselected sheets or pages. On confirmation, the installation stores selected rows,
  provenance, definitions, profiles and any requested views. The database, backups, saved
  query results and exports can contain sensitive data.
- Preview, ordinary import, file replacement and fixed-query refresh make no model call.
  Choosing model-assisted setup or asking a question later can send schema, samples,
  definitions, extracted document text and results to the configured provider.

## Connected assistants

- A [connected assistant](../deploy/mcp-connector.md) can receive Dataset
  descriptions, saved text, Report titles, links and actual result rows.
  A published Report can include detailed records. With additional grants
  it can request calculations on approved fields or create a private draft.
  The external host processes the conversation and tool results under its
  own account, region, retention and sharing policies.
- A personal token or OAuth grant authenticates tool calls to EtchBI.
  [Assistant sign-in](../deploy/mcp-connector.md#operator-setup) checks
  the selected ChatGPT or Claude client's public metadata at a fixed URL
  and returns an authorization code to that client after approval. Database
  credentials and the EtchBI browser session stay with the installation
  and the user's browser. Keep secrets, callbacks and bodies out of logs.
- The embedded card uses data the host already received. A copied value,
  downloaded result or conversation may remain available after revocation.
  The link back to the workspace checks the active browser account.

## Model traffic

Configurator and conversational agent calls compile system instructions and messages, including applicable Dataset schema and semantic context, user questions and prior conversation. Tool definitions and tool call history may include generated SQL, database query results, errors and other user-provided content. The precise contents depend on the call and its context; assume data returned by the source database can reach the provider. Model responses and tool calls return to the application. Restrict source permissions and avoid exposing data the provider should not receive.

The provider is chosen per workspace, or for the whole install when `ETCHBI_MODEL_PROVIDER_LOCKED=true`. Hosted services and self-run endpoints such as Ollama or vLLM receive the same kinds of content.

The OpenAI-compatible adapter sends model, converted system and conversation messages, token limit, streaming and usage options, reasoning settings, and when applicable tools and tool choice, plus configured extra body fields. It authenticates using the configured bearer or API-key header. For Opper it also sends function name, idempotency key, project and workspace identifiers, purpose and role as tags, and a parent turn identifier when present. A configured compatible endpoint receives the request and credentials; its own policies apply.

At their default URLs, the [Anthropic (Claude)](https://platform.claude.com/docs/en/api/openai-sdk) and [Google Gemini](https://ai.google.dev/gemini-api/docs/openai) presets send prompts and query results directly to Anthropic and Google, respectively. Both use the provider's OpenAI-compatible `/chat/completions` endpoint with a bearer token and default to non-strict tool schemas. Anthropic ignores the `strict` flag on this endpoint. EtchBI does not use Anthropic's Messages API or native prompt caching.

The Bedrock adapter sends Converse model ID, cleaned system and messages, maximum tokens and, when present, tool configuration, using AWS credentials through the runtime. Cache markers may be included. Identifiers or sensitive data can also appear within message content; do not assume content is anonymous.

The local metadata database holds application records including conversations, saved content, configuration and LLM call metadata. Call records include identifiers, purpose, model, prompt hash, token and cost data, context manifest, output and tool-call metadata as applicable. Application logs and provider or infrastructure logs may contain operational identifiers and errors; manage access and retention accordingly. Stored provider and database credentials use the credential vault; the running service must decrypt credentials to use them. Backups and the master key require separate protection. Consult the [threat model](threat-model.md) for limitations.

## Checking Opper retention

Have the provider or an organization administrator confirm the retention and payload logging settings for the exact project. Keep evidence in a private system. A project key alone proves neither setting.

For the optional local `make opper-zdr-preflight` check, create `docs/runbooks/opper-zdr-attestation.json` privately. Use the fields in [OpperZdrAttestation](../backend/shared/opper_zdr.py). Record the organization, project, verifier, timestamp and evidence location. Mark each confirmation true only when supported by the evidence. Keep the file out of commits. The command checks your record and the configured project ID. It cannot inspect the provider's settings.
