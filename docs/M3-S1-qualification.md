# M3-S1 — native qualification report

Date: 2026-12-09 (operator local date). Status: native lifecycle test sequence complete; final CI and maintainer review pending. Not an M3 or release acceptance.

## Baseline and scope

- Implementation branch: `m3-simplification`; tested source revision `c945164be78423ef5294478c7aa125672f105184`.
- Main planning baseline: `d8cf11d31c03831d4effc1ec78eb81abbb4ebb77`.
- Native evidence consists of maintainer-supplied terminal output and manual WebUI observations, not assistant-executed native tests or independent attestation.
- Disposable Fedora VM, separate rootless user accounts: Core-only (`virty`) and default full profile (`airty`). CPU inference, SELinux enforcing. Original Core-only data retained; existing NVIDIA deployment untouched.
- Pre-native CI run [48158201173](https://github.com/bugrakoc/AI-contained/actions/runs/48158201173) passed at tested revision. Native unittest discovery: 588 tests, 2 skipped, 586 executed passed. Skips are not passes. Final CI must cover this report/lock commit.
- Temporary CLI: `python3 -B -m lifecycle.s1`. Legacy CLI retained for build/acquisition during replacement. No legacy migration records required by new path.

## Reviewed local image identities

| Component | Exact image ID |
| --- | --- |
| Inference | `70c51e6e16e76652cb507fff97f882f439bc7d5e94646c1e8bdbf602681f7530` |
| WebUI (same image in both profiles) | `5b18d2638e5e5802888db6b4e36d8135a2b5cc73fbc7cfbc9006c187ec764e49` |
| Execution (full only) | `8e489443d13d1522d60d9f29c6ed33703600895096661d05861fa0c04bfb1754` |

Inference plan: `d2d14124995bcb8b43bda24578d2c8eb6b07cc2ab9508a3107f48ad79de419f9`. WebUI plan: `93415258a8ade34e8bb25f3fe5e3ccdba207c5ff52afe0d80a32ad0a517ac655`. Core artifacts and receipts transferred unchanged between test accounts; no Core base images needed for install of transferred artifacts. Model in both accounts: `qwen2.5:0.5b`, displayed ID `a8b0c5157701`, 397 MB. Full model manifest digest not recorded; tag acquisition was operator-approved and separate from runtime.

## Native acceptance evidence

| Check | Core-only | Default full |
| --- | --- | --- |
| Fresh install and healthy start | PASS | PASS |
| Exact local artifact selection | PASS | PASS |
| Status/doctor, rootless, enforcing | PASS | PASS |
| Resources | 2 containers, 4 volumes, 3 secrets; no Execution/IPC | 3 containers, 5 volumes, 4 secrets; IPC active |
| Read-only rootfs, no privileges, five zero capability sets, NoNewPrivs | PASS | PASS |
| Scoped mounts, read-only model volume, internal Core bridge | PASS | PASS |
| Administrator login, response generation, history | PASS | PASS |
| Core-only machine/tool denial | 14 authenticated backend checks passed (including allowed inference probes) | N/A |
| Execution non-root, loopback-only, socket ownership/modes, workspace | N/A | PASS |
| Authenticated WebUI machine command and byte-exact file transfer | N/A | 9 checks passed |
| Explicit persistent workspace upload, API/command cwd and root | N/A | PASS |
| Disposable offline Execution functional smoke | N/A | PASS |
| Independent WebUI repair | PASS, inference identity unchanged | PASS, both other IDs unchanged |
| Independent Inference repair | PASS, WebUI identity unchanged | PASS, both other IDs unchanged |
| Independent Execution repair | N/A | PASS, WebUI recreated, inference unchanged |
| Repeated installation | Preview returned already-installed | Apply returned already-installed, no identity changes |
| Dry-run start/stop/repair | PASS | PASS |
| Stop/start and reboot | PASS | PASS |
| Missing permit startup inhibition | PASS, real direct systemd starts refused | Not repeated |
| Manifest/source mismatch | PASS, actual changed manifest refused | Not repeated |
| Missing image | PASS, injected inspect failure | Not repeated |
| Failed health validation | PASS, injected exception after native start; cleanup and restart | Not repeated |
| Mismatched existing install / omitted component request | PASS | Not repeated |
| External IPv4/IPv6/DNS and gateway port probes | Not repeated in Core-only | 12/12 expected unsuccessful connections/resolutions |
| Filter allowlisted GET and raw port denial | Allowed GET verified | 3/3 PASS |
| Inference model-management and unknown API denial | Not repeated | 7/7 HTTP 403 |
| IPC non-socket collision | N/A | Real startup failure, unexpected file preserved, normal recovery PASS |
| Unrelated container and volume | Not separately tested | Stop/start preserved running container ID and exact file checksum |

Core-only backend checks verified disabled machine/tool server/custom tool/function flags, no usable machine, blocked machine execution/file/schema and protected configuration/tether routes, and allowed inference tags/version. No Execution key, workspace, mount, socket or service created. Generation succeeded but the tiny model's answer to the capital-of-France prompt was incorrect; answer quality is not qualified.

Full-profile IPC directory mode 0770; socket mode 0660, UID:GID 1001:0 inside Execution, mapped host ownership. WebUI mount read-only, Execution mount read/write. No model/UI volume, GPU device or container-engine socket at tested Execution paths. WebUI only published at 127.0.0.1:18080. Direct authenticated UDS health/cwd succeeded. WebUI API checks also denied unauthenticated machine access and five prohibited routes; machine listing did not expose key. Offline smoke validated pinned Python dependency consistency, DOCX/Pandoc, LibreOffice PDF conversion, Poppler, XLSX formula recalculation, PPTX conversion, English/Turkish OCR, NumPy/pandas/SciPy/Matplotlib and FFmpeg/FFprobe lossless audio round trip. Tests used no persistent mounts.

Both native reboots changed boot IDs; target static, linger off, no unintended startup. Explicit start recreated containers with original persistent volumes and secrets; model and chat history retained. Full-profile IPC permissions restored and machine/file browser available after reboot. Full-profile proof file `/home/user/workspace/s1-persistent.txt` SHA-256 `6631a3eb489cbefe46702696a753705d98633a64979bd4680cf183fac9e7b7bc` unchanged through all subsequent repair, reboot, failure and stop/start tests.

Final unrelated resource test: `s1-unrelated-container` ID `da1be06206a3eb1e7c8fd4326ae1153c6b31b0acf22e850112d66ff8d6918fd8` stayed running, including while all three project containers were absent. Its `/sentinel/proof.txt` SHA-256 `84e0db5a6f1d4ffd446bfff14341a2af1451a00915fbd06da26dc19a274c89db` unchanged. Project workspace checksum also unchanged. Unrelated test only covers stop/start, not future uninstall/update.

## Findings and changes

1. Exact Execution APT closure initially refused because signed repository resolution changed `libdbus-1-3=1.16.2-2` to `1.16.6-0+deb13u1`. Operator reviewed and applied this single-line lock change locally, approved new acquisition and offline build. No relaxation of exact lock, signature, hash, or offline installation checks. 336 Debian packages + 12 Python wheels, 348 archives, 386501963 bytes. Acquisition plan `45a8f49896147f9115715d7420136c8907f18829feddf8517f028ea3804cc561`; offline build plan `b72adc7f9af10888d9dc4bcd838488f888f89461612785763807f396a408b0b9`. Recorded lock SHA-256 `0fcbb83fe97a91513aa29b5a25b5a258a22a849821e53d373ab438d96766024f`. The qualified image was built with that lock. This commit records the tested dependency change, not new lifecycle code. Artifact record is local controlled-build evidence, not independent attestation.
2. Direct upload using directory "." placed a synthetic file in /home/user (tmpfs), despite API cwd, file browser root and command cwd correctly reporting /home/user/workspace. Explicit absolute workspace upload passed and survived all lifecycle tests. Do not claim relative upload persistence. Ordinary browser upload destination and model-generated file handling need end-to-end verification before integrated M3 acceptance; if normal usage can lose files, correct that path or make temporary behavior explicit. No demonstrated host escape.
3. No S1 lifecycle code corrections required during native testing. Net source reduction remains an S4 goal, not an S1 result.

## Limitations / remaining gates

- Model-driven tool invocation is not verified; authenticated command/file API success is not a substitute. Validate actual model-driven tool invocation and normal browser upload persistence during integrated qualification, or explicitly obtain maintainer agreement to a narrower S1 exit.
- Gateway TCP/443 refusal on Core containers does not prove all host services inaccessible. External probes cover only tested destinations; network configuration and process checks are not proof against arbitrary escape. No independent adversarial runtime assessment.
- Missing-image and health failure were injected, not actual image removal or a genuinely unhealthy container. Manifest/source mismatch and missing startup permit were separately tested, not a complete interrupted initial publication with every partial-state outcome.
- Two skipped native suite cases not credited; final CI and integrated tests remain required.
- CPU disposable environments only; NVIDIA runtime/normalization S5 separately authorized. Temporary model provisioning and legacy build selectors/receipts remain transitional; S3 provisioning and S4 retirement still planned.
- No add/remove Execution, backup/restore, update/rollback or uninstall acceptance yet. No main merge, live deployment cutover, release or S2 authorization.

Recommendation: review this bounded native S1 evidence and unresolved items after final CI. Do not mark untested cases passed. S2 begins only on maintainer approval.
