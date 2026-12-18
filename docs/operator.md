# Operator guide (S4)

**Development only; S4 accepted within documented qualification scope on 2026-12-10; S5 not started.** Use the checkout at an explicitly reviewed revision in a disposable Fedora x86-64 account. Run `./ai-contained` as the unprivileged local owner with SELinux enforcing. Do not run as root, connect to a remote engine, disable protections, or adopt an existing historical deployment.

## Commands

| Command | Effect |
| --- | --- |
| `install` | Full profile, or reattach a retained installation (then explicitly start) |
| `install --without-execution` | Fresh Core-only profile |
| `start [component]`, `stop [component]` | Direct actions on installed services |
| `status`, `doctor` | State and more thorough host/runtime checks |
| `repair [component]` | Restart/verify reviewed services; refuse unknown residue |
| `update [component]` | Select current checkout's reviewed inputs; prepare first, then back up and switch if changed |
| `rollback component` | Switch to the recorded previous image; does not revert data |
| `add execution`, `remove execution` | Add/remove optional Execution; retain workspace and images |
| `customize execution --apt tree --python humanize` | Replace the complete desired set of additions |
| `backup [--include-models]` | Same-installation recovery archive; models omitted by default |
| `restore [backup]` | Choose a compatible backup, verify it and restore into fresh volumes |
| `uninstall` | Detach services, retaining configuration, data, credentials, images and backups |

Prefix each command with `./ai-contained`. Use `--dry-run`, `--json`, or `--verbose` before or after the command. Dry-run performs read-only inspection and does not apply, acquire, or write generated units; generator validation is deferred. JSON output is intended for inspection/automation, not unattended approval. Noninteractive maintenance requiring consent fails closed. Start/stop are direct operator actions.

## Installation and customization

Default installation includes Inference, WebUI and Execution. Automatic mode detects an NVIDIA display-class device, requires reviewed CDI and SELinux prerequisites, and refuses an unsupported setup. Use `install --mode cpu` to explicitly choose CPU. No silent security changes. CPU inference may require substantial RAM and be slow. Open WebUI is loopback-only at http://127.0.0.1:18080.

Images are selected by verified immutable local receipts matching the reviewed recipes and locks. A receipt is local evidence, not independent supply-chain attestation. Upstream base images are not needed to reuse a standard built image. Missing images are acquired and constructed only after approval. Offline builds use exact inputs, no network and no implicit pulls. The explicit customization approval covers necessary signed APT dependency additions from the reviewed repositories; the resolved versions and hashes are verified automatically before construction. Declining the initial approval prevents resolution and acquisition. No base package upgrades or replacements are permitted. Unversioned customization reuses a compatible prior resolution when unambiguous. Explicit forms are `--python humanize==4.17.0` and `--apt tree=2.2.1-1`; only explicitly listed binary Python wheels are supported, no implicit dependency downloads. APT allows reviewed additions, not base replacements/upgrades. Repeat each flag for more packages. Empty customization selects standard Execution. Python additions are installed in an isolated environment; invoke them with `/opt/ai-contained/packages-v1/bin/python -I` inside Execution, not the system interpreter. The customization provisioning preview's `reuse local image` describes the standard parent; a different requested derivative may still require acquisition and construction after approval. Inspect `--json --dry-run` for detailed reviewed scope. Do not manually alter installed containers or their receipts.

## Maintenance and recovery

Updates refer to the reviewed software inputs in this checkout, not automatically discovered upstream releases. They preserve exact existing customization locks; if that resolution cannot be reproduced, the operation refuses. No-op updates avoid downtime. Full-stack updates prepare all changed images before a shared backup and configuration switch. A change to reviewed runtime policy/installer may currently refuse switching or rollback from an older image; do not bypass this check. Incompatible or ambiguous local receipts are not silently adopted.

Backups omit images and secrets; they are not portable disaster recovery. Restore requires the same installation, UID namespace, profile, hardware mode and image selections, so a pre-update backup may require image rollback first. Restore retains original volumes. Uninstall retains all persistent data and images; install reattaches the retained profile, leaving it stopped until start. No purge, global prune, automatic old-stage cleanup or historical migration command. Unexpected state requires inspection, not speculative deletion. On failed publication/start, inspect `status --json`, `doctor --json` and the reported backup or staging path before explicit recovery. A generic `Local command failed: systemctl` can indicate a real startup failure such as a port conflict; inspect `journalctl --user -u ai-contained-webui.service` and the affected unit/container state. `doctor --json` reports structural checks; `runtime_validated: false` does not invalidate separately recorded native functional evidence. Do not assume data migrations were reversed.

## Qualification

Hosted regression tests are not native proof. Follow [S4 native qualification](M3-S4-qualification.md). Historical workflows and evidence remain at the [accepted S3 tree](historical-evidence.md), not in the live command surface.
