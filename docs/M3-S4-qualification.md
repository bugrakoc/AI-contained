# M3-S4 native qualification

**Status: planned, not performed.** No existing deployment normalization, physical NVIDIA testing, main merge or S5 work is authorized. Use disposable Fedora KDE VM accounts. The maintainer runs commands and returns evidence in manageable batches. Confirm each account's actual state and disk space before mutations. Never purge old data, receipts, stages, images or unrelated resources.

## Initial baseline

From the existing `~/AI/AI-contained-S1` checkout, verify branch and a clean working tree, fast-forward only, record exact HEAD and run `./ai-contained --help`, `./ai-contained status --json` and `./ai-contained doctor --json`. Record `podman ps --all` and `df -h`; inspect relevant receipt/backup/staging inventory without printing secrets. Check SELinux enforcing and rootless local Podman. Do not use old internal CLI.

## Matrix

| Scope | Test and required evidence |
| --- | --- |
| Existing full profile (virty) | Read-only preview, declined approval, no-op update with no acquisition or stop; compare current receipt/volume IDs and unrelated sentinel. |
| Routine | Start/stop/repair with correct scope, actual health and persistence after restart/reboot. |
| Customization | Reuse already qualified standard and Python/APT/combined artifacts; exercise a genuinely new reviewed package acquisition and offline build; approve only after review. Verify installed package versions and runtime policy. Test refusal/failed build and retained stage; unrelated resources untouched. |
| Image maintenance | Change Execution image, coordinated update when a second genuinely different reviewed image is available; one backup before change; rollback selects prior image; no claim of data reversal. |
| Backup/restore | Known marker/data, ordinary backup, compatible list, full archive verification, restore into new volume with old volumes retained; corrupt fixture refused. |
| Optional profile (airty) | From verified stopped full profile remove Execution and inspect omitted resources, re-add with retained workspace; confirm Core chat and denial of arbitrary tools while absent. Data-preserving uninstall/reattach/start. |
| Fresh installation | Separate disposable clean account(s), subject to maintainer authorization and capacity. Actual full and Core-only install; Core excludes Execution pulls/build and runtime resources. Reuse only where appropriate; qualify at least one fresh standard Core acquisition/offline build if resources permit. |
| Confinement | Verify exact immutable IDs, network=none for Execution, read-only root, capabilities, no-new-privileges, restricted mounts, no engine socket, no GPU for Execution/WebUI, loopback WebUI, no unauthorized tools, no host protection changes. |
| Functional | Local chat, model-driven Execution invocation and browser upload/Q&A with synthetic content; verify persistence or report limitations. Run disposable `bash scripts/execution-smoke.sh`, `bash scripts/execution-functional-smoke.sh`, `bash scripts/execution-workspace-smoke.sh` on reviewed installed Execution. |
| Negative boundaries | No dry-run mutation, declined/no interactive approval, failed acquisition, tampered receipt/archive, unexpected residue and unsafe deployment failure handling. Use controlled fixtures; avoid deliberate damage to active data. |

Document exact revision, CI, per-test environment, evidence, PASS/FAIL/NOT TESTED and reasons. Distinguish native tests from mock regressions and historical S1–S3 evidence. Do not waive outstanding limitations or mark S4 accepted without explicit maintainer approval. S5 and the existing physical deployment are out of scope.
