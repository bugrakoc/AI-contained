# Cloud integration (approved direction, implementation pending)

Support existing ChatGPT and Claude subscriptions through official Codex CLI and Claude Code CLI authentication and supported Open WebUI agent integrations. No mandatory API credits. Conventional provider APIs may be optional later. Subscription entitlements, supported models, limits and terms can change; verify current eligibility and official integration details at implementation and each upgrade. No unofficial OAuth-to-API proxy, browser token extraction or reverse-engineered consumer endpoints.

Prefer the official CLIs and native Open WebUI integrations; add only a narrow adapter when a demonstrated missing capability requires it. This personal deployment does not require a general orchestration platform, centralized identity or a custom data-loss prevention system. Keep actual disclosure review and independent isolation; if upstream integrations cannot enforce a required boundary, limit or disable that capability rather than silently weakening it or building an elaborate substitute.

## Delegation

Cloud agents plan, decompose and evaluate; local models process files, invoke approved tools and return bounded results. Evaluate the documented Open WebUI native agent integrations and sub-agent support independently: native CLI integration does not establish that ordinary model delegation works with that agent. If necessary implement a narrow MCP tool (e.g. delegate_to_local) backed by Core, not an arbitrary shell or generic WebUI API proxy.

The interface accepts a task and authorized workspace scope, enforces a local model target and tool allowlist, limits time/output/iterations, prevents recursive or paid-cloud delegation by default and returns only approved results. Keep local traces local. Disable native cloud-agent tools that bypass the intended access boundary, where possible; enforce independent confinement. Prefer sequential local workers initially for a 12 GB GPU and limited RAM; benchmark and make model/context configurable.

## Privacy and cost

Hybrid mode is explicit opt-in; local-only is default. Cloud agent cannot mount private workspace or chat data, but the harness can still transmit information in requests or delegated results. Audit all outbound channels including initial prompts, tool results, context accumulation, files, background summarization/title generation, plugin calls, provider SDK telemetry and agent logs. Route background model tasks locally by default. Require actual-content review for sensitive transfers; do not rely solely on model redaction. If native integration cannot enforce required disclosure gates, restrict hybrid use to non-sensitive tasks or leave the feature disabled pending operator decision.

Measure subscription usage where the official interfaces expose it, otherwise report measurable proxy metrics (calls, tokens if available, time); do not invent quotas or guaranteed savings. Bound delegation and retries. Explicit user consent for provider selection, credentials and any paid API usage; no silent API fallback. Subscription terms and privacy obligations apply; do not present cloud processing as equivalent to offline processing.

## Credentials and execution

Use official login flows with per-provider persistent credential storage, isolated service identities and limited scratch. Neither CLI has the private workspace, general web API keys, container socket or provisioning authority. Restrict provider-only network destinations including auth endpoints; verify DNS, redirects and TLS handling. Test nested CLI sandbox compatibility under rootless Podman/SELinux without disabling the outer protections. No automatic CLI installation or updates. If safe operation of both CLIs in one Cloud container is not demonstrated, disable the affected integration and seek operator decision before altering architecture.

## Upstream references to revalidate

- https://docs.openwebui.com/getting-started/quick-start/connect-an-agent/codex-cli/
- https://docs.openwebui.com/getting-started/quick-start/connect-an-agent/claude-code/
- https://code.claude.com/docs/en/legal-and-compliance
- https://github.com/openai/codex
