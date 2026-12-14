# Remote MCP servers (Phase 6.5)

SimAI can use tools from remote [Model Context Protocol](https://modelcontextprotocol.io)
servers over **Streamable HTTP**. Each tool is reviewed and turned on by the owner one at a
time. Until then the assistant never sees it.

Supported: `tools/list` and `tools/call`, with no auth or a static bearer token. Not
supported (yet): MCP OAuth, stdio servers (Phase 10, in a sandbox), resources, prompts,
sampling, elicitation and roots. SimAI declares **no client capabilities**, so a server
cannot ask it to run a model, show a form or list files.

## Using it

1. **Connections → Manage MCP servers → Add server.** Enter a name, the server's https
   endpoint (for example `https://example.com/mcp`) and, if the server needs one, a fixed
   access token. SimAI connects once through the SSRF guard and lists the server's tools.
2. Every tool starts as **awaiting review**. Its name, description and parameter schema
   are shown as plain text.
3. Pick a **category** and turn the tool on. The category decides when the policy engine
   asks you first:

   | Category | Asks for approval |
   |---|---|
   | Outgoing message (default) | every call |
   | Delete / irreversible | every call |
   | Reversible write | no, unless the run is tainted |
   | Sensitive read | no, unless the run is tainted |
   | Read only | no, unless the run is tainted |

   Financial and privileged categories cannot be chosen for a remote tool.
4. **Whatever the category, a remote tool asks for approval once a run is tainted.**
   That covers runs started by mail, RSS or webhooks and runs that already read untrusted
   output, including the output of any MCP tool. The tool's arguments leave SimAI, so
   injected text could otherwise use them to send your data out.
5. **List tools again** refreshes the definitions now. SimAI also does it once a day.
   **Turn off** and **Remove** take effect at the next run step.

## Rug-pull protection

The definition you approved (name, title, description, input schema) is pinned by
hash. If the server later changes it or stops offering the tool:

- the tool becomes **changed** (or **no longer on the server**) and is no longer
  offered;
- you get a high-priority notification linking to the MCP page;
- an approval you gave earlier for that tool no longer runs it. The executor's
  `schema_changed` check denies the call because the local tool version comes from the
  approved hash;
- you review the new definition and turn the tool on again, if you still want it.

## What SimAI does with remote content

| Remote content | Handling |
|---|---|
| Tool description and title | cut to 1,024 and 200 characters; neutralised (`<`, `>`); prefixed with "Remote tool from the MCP server '…'; its output is third-party content" |
| Annotations (`readOnlyHint`, `destructiveHint`, …) | ignored; only the owner's category counts |
| Input schema | a JSON Schema subset (types, properties, required, additionalProperties, items, enum, const, anyOf/oneOf/allOf, local `$ref`, length/number/item limits). `pattern` is not evaluated (ReDoS). Anything else, including `x-mcp-header`, `patternProperties`, `if/then` and remote `$ref`, makes the tool **not supported**. Descriptions inside the schema are cut to 300 characters |
| Arguments | validated against the approved schema before they are sent |
| Output | text, embedded text resources and resource links only. Images and audio are dropped. The output is limited to 16,000 characters, always untrusted and taints the run |
| `input_required` with requests | refused; the call fails |

## Network

- Requests go through `core/netguard.py`: https only, every resolved address must be
  global (no private, loopback, link-local or metadata addresses), and the connection is
  pinned to the checked IP with TLS verified on the name. **Redirects are refused.**
  Answers are limited to 1 MB and calls to 30 seconds.
- Protocol: revision **2026-07-28** first (stateless, `_meta` and the
  `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers). If the server answers
  like an older server (a 400/404/405 without a modern MCP error code, or `-32022`
  listing only older versions), SimAI falls back to **2025-11-25** with `initialize`
  and `Mcp-Session-Id`. An expired session is re-created once. The era is remembered per
  server.
- The bearer token is stored encrypted in the vault (`mcp.bearer`). It is sent only to
  the server's URL, never returned by the API and deleted with the server.

## Limits

- At most 10 servers per owner and 200 tools per server.
- One owner per installation. Approved tools are loaded for every run, and the handler
  checks the owner.
- An `MCP-Protocol-Version` mismatch between processes is harmless: each process
  negotiates on its first call.

## Tests

`tests/unit/test_mcp_units.py`, `tests/integration/test_mcp.py` and
`web/e2e/mcp.spec.ts`, all against `tests/support/mcp_stub.py` (modern and legacy modes,
SSE answers, bearer token, a prompt-injection tool, rug-pull, `input_required`). See
TESTING.md.
