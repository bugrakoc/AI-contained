# M3-S2 qualification — 2026-12-09

**Disposition: tested lifecycle scope passed; maintainer acceptance pending.** S1 was accepted at `7ad238aa5d9c3b541389d8393422cdb3faa8378d`. S2 implementation and positive native tests used `df6a786b2c0419e2425e3526f4891bda524e38fd` ([CI 48290556617](https://github.com/bugrakoc/AI-contained/actions/runs/48290556617), 660 tests). The final diagnostic-only revision `a96f51819d8a754a58635ce9b50b4a9ddd57d256` passed targeted native regression and [CI 48368039420](https://github.com/bugrakoc/AI-contained/actions/runs/48368039420): 666 tests, OK. No positive lifecycle rerun at the diagnostic-only revision; guards and successful-operation paths unchanged. Evidence is maintainer-operated terminal output and browser confirmations, plus repository CI, not an independent runtime audit.

## Environment and image evidence

Disposable Fedora KDE CPU VM, Podman 6.2.1, rootless, SELinux Enforcing; separate accounts `virty` (initial Core-only) and `airty` (initial full/local). Existing physical NVIDIA deployment and main untouched. Clean exact branch checkout verified. Model `qwen2.5:0.5b`, ID `a8b0c5157701`, 397 MB. Generation functionality, not answer accuracy, qualified.

| Component | Original image ID | Alternate image ID | Reviewed build plan |
| --- | --- | --- | --- |
| Inference | `70c51e6e16e76652cb507fff97f882f439bc7d5e94646c1e8bdbf602681f7530` | `4eb496a5b606d4b694ae6821d034486570bd2ee8430e09bd393f3aff464ba15b` | `d2d14124995bcb8b43bda24578d2c8eb6b07cc2ab9508a3107f48ad79de419f9` |
| WebUI | `5b18d2638e5e5802888db6b4e36d8135a2b5cc73fbc7cfbc9006c187ec764e49` | `276e5a2b3087c55e57f782d7c9e4ce0db061ae48ded1e1f53e90cb0e4ed3241a` | `93415258a8ade34e8bb25f3fe5e3ccdba207c5ff52afe0d80a32ad0a517ac655` |
| Execution | `8e489443d13d1522d60d9f29c6ed33703600895096661d05861fa0c04bfb1754` | `70aa03692cea3af47acf901d47672426e4d2ffd8e08fc4523fd32a251529eb5f` | `b72adc7f9af10888d9dc4bcd838488f888f89461612785763807f396a408b0b9` |

Explicit base pulls approved for missing pinned Python/WebUI bases. Same-plan controlled offline rebuilds produced distinct immutable IDs, not merely new tags. Original image tags retained separately; original Execution cached build record moved intact to a private holding directory to allow a new controlled build (336 Debian packages, 12 wheels, 386501963 bytes). Original receipts retained. These are qualification-only operator procedures; no supported rebuild override or import command added. Alternate artifacts transferred between trusted VM accounts via OCI archives (5.6 GB total), original receipts and checksums; IDs/platform verified, existing publication/receipt/runtime-policy functions used. No credentials or user volumes transferred. Same-plan distinct artifacts demonstrate switching, not upstream-version compatibility or independent supply-chain attestation.

## Native results

| Operation | Core-only / virty | Full / airty |
| --- | --- | --- |
| Default backup | PASS stopped | PASS running |
| Model-inclusive backup/restore | PASS running | Not repeated |
| Historical restore | PASS running | PASS running |
| Inference update/rollback | PASS running | PASS stopped update, explicit start, running rollback |
| WebUI update/rollback | PASS running | PASS running |
| Execution update/rollback | N/A | PASS running |
| Fresh Execution add | PASS running, fresh workspace | N/A |
| Execution remove | PASS stopped after addition | PASS running |
| Execution re-add | PASS stopped, restored dormant workspace | PASS running, retained workspace, alternate image |
| Dormant workspace backup/restore | PASS stopped | Not repeated |
| Data-preserving uninstall/reinstall | PASS stopped Core with dormant workspace | PASS running uninstall, detached reboot, reinstall stopped |
| Explicit post-reinstall start | PASS after dormant restore and re-add | PASS full profile |
| Rejection paths | PASS targeted checks | PASS invalid images and cancelled rollback |
| Unrelated container preservation | Not separately repeated | PASS through maintenance, detach/reinstall; stopped on reboot, explicitly restarted |

Core backup evidence: `s2-backup-01f2c34cef28e381` default; `s2-backup-0e2bef6d07c19b3a` model-inclusive. Historical restore removed the later test chat from the selected UI mapping; newer restore recovered it and the small model. New volumes created, original volumes retained; excluded model mapping unchanged during default restore. Full backup evidence: `s2-backup-e38c0dc4ff1bf76a` and `s2-backup-36b14e36f50324c5`; historical restore excluded later proof file, newer restore recovered it. Full active data mappings after recovery used `ai-contained-s2-restore-07a6f62002ee43d8-{cache,ollama-state,ui,workspace}` and original models volume. Both proof checksums survived subsequent maintenance. Pre-switch backups were completed for all successful image switches; active/previous selections and actual container image IDs verified. Stopped operations stayed stopped; running operations resumed healthy, with explicit startup after stopped changes. Browser authentication/history/generation and applicable file browsing/download confirmed by maintainer.

Optional transitions retained exact workspace mappings and rotated only dedicated Execution credential. IPC directory and socket disappeared on removal and returned with reviewed modes on addition. Core route denial probe passed as part of running removal; browser confirmed Execution unavailable. Fresh addition on virty created `ai-contained-workspace`, wrote proof file; stopped removal retained workspace and inhibited startup. Backup `s2-backup-757d0f36803e2ed9` included dormant workspace. Core uninstall/reinstall preserved all 12 volumes, three credentials, network ID and rollback pointers; four managed unit files recreated, none running. Separate detached doctor output omitted in pasted Core test, but successful uninstall internally verified absent runtime. Stopped restore into fresh `ai-contained-s2-restore-30be317d647f7f06-{cache,ollama-state,ui,workspace}` retained model mapping and all old volumes. Stopped re-add reused restored workspace, fresh credential, explicit startup healthy and browser proof download passed.

Full uninstall retained 14 volumes including unrelated sentinel, four credentials, six artifact records, network identity, image selections and metadata; zero loaded/installed managed units and no managed containers. Detached reboot preserved state; start refused and WebUI loopback connection failed. Reinstall recreated six unit files without auto-start; explicit start restored model, workspace, scientific imports and browser functions. Full network identity unchanged throughout; Core network identity unchanged through Core detach/reinstall. Unrelated sentinel ID `034e18906ae9f0befba6f49b69cd7c354ee7a6a65cae5b9be266ae82dc726c0e` and uptime unchanged during operations except expected reboot boundary. It was explicitly restarted after reboot. Sentinel entrypoint rewrites the same test proof on startup, so post-reboot matching checksum alone is not proof of byte persistence across reboot; volume and container identities were retained.

### Proof checksums (SHA-256)

- Full S1 file: `6631a3eb489cbefe46702696a753705d98633a64979bd4680cf183fac9e7b7bc`.
- Full S2 restore file: `3f3bbe170566e520e55a85eb41e2fb3679ce6e92c1e4777486e7eefde1ef4b10`.
- Fresh Execution file on virty: `8801bf1b8358d4ea0cae510d2ecaeda91de1ec9597c5e194a85a378899d20b51`.
- Unrelated sentinel file: `4c1fb4e5c414dc556ba94088b4094f2bff1af49cbaeac3ba9f160a49efae9225`.

## Negative regression and corrections

Invalid same-image/mutable-tag/nonexistent/unreviewed/wrong-component selections and cancellation refused; running container IDs, selected images, mappings and proof hashes unchanged. Wrong-component CLI test initially exercised selection invariant; separate direct validator test confirmed actual component mismatch. No previous-image rollback refused. A single apparently correct rollback approval input was refused; retry succeeded, cause unconfirmed, no bypass. No evidence of destructive behavior.

An intentionally corrupted copy `s2-backup-641d2b0e53e63a58` of valid `s2-backup-6aaa7f03f4a61a55` had one byte changed without size change. Actual digest mismatch confirmed directly; preview refused, state unchanged. Diagnostic correction wraps specific validation errors without globally exposing raw exception details. Six added tests cover no previous image, proposed-image inspection failure, missing receipt, wrong component, suppression of arbitrary receipt-error detail, and missing archive; existing corruption test asserts precise message. Final native regression on corrected revision refused corrupted archive, absent rollback, nonexistent image and unreviewed local base, all exit 1; doctor and complete volume inventory identical before/after; valid backup preview passed (not applied). CI ran 666 tests successfully. No changes to authorization, archive digest logic, lifecycle success paths, schema or runtime confinement.

## Remaining limitations and disposition

- S2 native positive operations and exercised rejection paths passed. No native deliberate post-publication activation failure, partial-publication interruption, disk exhaustion, real power-loss crash or hostile concurrent same-UID process tests; relevant simulated guard/containment tests do not establish native failure recovery. No generalized replay or recovery engine proposed.
- Same-plan image switching only; actual cross-version data/schema compatibility and changed runtime-policy recipes not qualified. Image rollback does not reverse application data migration. Backups same installation/namespace/profile/image set and local retained resources, not portable disaster recovery; no encryption, automatic purge, off-host backup or large-model stress testing.
- Carry forward S1 limitations: ordinary browser upload destination/persistence, relative upload placement, actual model-driven tool invocation, limited network probes and synthetic failures. Manual authenticated file operations and small-model generation do not establish these. No fresh exhaustive network/confinement attack test; routine health/confinement checks passed. Core-only authenticated browser usability checked, not a new exhaustive backend denial matrix. No GPU validation of replacement path; S5 separate authorization required.
- Reboot while detached exercised on full profile only. Core-only uninstall/reinstall checked stopped state with dormant workspace; no second reboot needed for this bounded qualification. Test accounts now both stopped, installed full profile (virty explicitly gained Execution during qualification); original mappings/archives retained, deliberate corrupted test copy and temporary image transfer files retained. Airty remains on positive-test source revision; virty on diagnostic correction. No cleanup performed. No production release or merge.
- S1 historical qualification and M3.6 functionality retained as separate evidence, not silently recredited as S2 tests. S3 provisioning/cache simplification, S4 retirement/CLI consolidation, S5 integrated qualification and separately approved normalization remain outstanding.

**Recommendation:** accept the bounded S2 lifecycle scope with the explicitly recorded limitations, then authorize S3 separately. Do not mark S2 accepted until the maintainer explicitly agrees. No existing NVIDIA deployment mutation or main merge authorized.
