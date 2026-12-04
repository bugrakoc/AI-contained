# M3.6 clean-host native validation

Run only on the dedicated clean Fedora VM, as the unprivileged owner
of the test deployment. No host shared folders or host GPU passthrough
are required. CPU mode is intentional. Keep SELinux Enforcing and both
device-access booleans unchanged. This procedure does not authorize
host packages, model downloads, purge, forced image removal or any
operation on the migrated deployment.

Use at least 16 GiB RAM, 8 virtual CPUs if available and ample local disk
space (80–100 GiB virtual disk recommended; check actual free space).
The runtime CPU memory limit is a ceiling, not a reservation. The
initial stack starts with an empty model inventory. Reserve actual
inference and NVIDIA testing for their separately reviewed gates.

## A. Host check

From an interactive Konsole in the Fedora VM:

```sh
mkdir -p ~/AI
cd ~/AI
git clone --branch m3-lifecycle --single-branch https://github.com/bugrakoc/AI-contained.git
cd AI-contained
bash scripts/m36-portable-validation.sh host
```

If the host prerequisites fail, report the output before changing
host packages or policies. The helper does not install prerequisites.
The acquisition preview does not pull images; Podman can initialize
its local rootless storage during an inventory query.

## B. Initial acquisition, build and install

After a clean host check, run the following as one interactive batch.
Each approval is still required, including the exact displayed build
or acquisition digest on the original builders.

```sh
./ai-contained pull-bases --apply &&
./ai-contained build-core &&
./ai-contained build-execution --portable --acquire &&
./ai-contained build-execution --portable --build-cached &&
bash scripts/m36-portable-validation.sh install
```

The installation helper selects exact recorded immutable IDs only if
there is exactly one artifact per component. It shows the install
preview first, then prompts for INSTALL and administrator credentials
through the CLI. Use synthetic test credentials, not personal passwords.
Never include credentials in a submitted transcript. The helper then
tests stopped status, explicit startup and running status. Open
http://127.0.0.1:18080 **inside the VM**, sign in and verify the
application loads. No model is required at this stage.

If any step fails, the chain stops. Do not blindly repeat the whole
build chain: completed builds are deliberately not overwritten.
Report the failed command and its sanitized diagnostic. No automatic
recovery or deletion is required.

## C. Data-preservation and package gates

After the initial native installation has passed, run:

```sh
bash scripts/m36-portable-validation.sh lifecycle &&
bash scripts/m36-portable-validation.sh packages
```

The first batch verifies exact synthetic workspace contents before and
after selecting restored volumes, returning to original volumes,
uninstall/reinstall and stop/start. It prompts for the exact backup
name and restore token shown by the CLI. All created data, backup
archives and restored volume sets are intentionally retained.

The second batch creates two small exact previously reviewed fixtures:
Python humanize 4.17.0 and APT tree 2.2.1-1. It acquires and builds each
against the portable base, lists candidates, asks for the exact slot
and activates it with disposable qualification, verifies real runtime
functionality, then rolls back. The original pins/archives may have
become unavailable upstream; a missing exact package must fail rather
than substitute a different version or hash.

## D. Remaining final gates

Separately validate an actual model response and WebUI conversation
persistence; model acquisition must be independently approved and
must not grant runtime network access. Validate Core update/rollback
using two distinct, legitimately recorded local build artifacts, not
relabelled arbitrary images. Validate rejection of removal of active,
previous and backup-referenced images, then removal of an explicitly
selected unused artifact with no container consumers. Test a cold
restart of the VM, cancellation, and unrelated-resource preservation.
No automatic image-retention quota or purge is implemented by this
helper.

Do not infer native success from the source regression suite. Record
the exact revision, actual command results and any skipped checks.
M3.6 is not accepted until the scoped final results are reviewed by
the maintainer.

## First clean-host run: dependency-lock refresh

Fedora 45, Podman 6.2.1, systemd 262, Python 3.15.2, cgroup v2,
rootless overlay storage, SELinux Enforcing. At 5059092 the host
regression suite ran 516 tests with 2 skipped and no failures.
All three pinned upstream bases were acquired successfully; the
incorrect shortened BUILD approval was rejected, followed by
successful approved offline Inference and WebUI builds and publication
of their local receipts. Execution acquisition stopped at the exact
APT simulation/lock comparison, before downloading package archives.

The maintainer-supplied acquisition log showed 27 version changes
in the LibreOffice/UNO/fonts family (25.2.3 -> 26.8.3.1 Debian
revisions), three added dependencies and two no-longer-required
dependencies. The reviewed retry lock changes only those rows
(329 -> 330 total additions). Retain the same pinned base, Python
wheel lock, signed-repository checks, exact APT simulation and
offline inventory verification. This is a proposed new locked
build, requiring fresh acquisition/build approval; it is not
evidence of successful installation or a full upstream security
review. Six already-installed base packages were reported upgradable
(libssl3t64, libzstd1, login.defs, openssl-provider-legacy, openssl,
passwd); these are not silently upgraded in this retry and remain
a separate release security-review item.

The live Debian repository drift is a reproducibility limitation.
Consider a reviewed dated archive snapshot or distribution of
verified build artifacts before release rather than silently
refreshing locks during installation. The failed acquisition stage
is retained in its previous plan-specific cache directory. A changed
lock produces a fresh portable acquisition slot; no manual cache
deletion, repeat base pull or repeat Core build is necessary.

Retry only:

```sh
git pull --ff-only
python3 -B -m unittest discover -s tests -q &&
./ai-contained build-execution --portable --acquire &&
./ai-contained build-execution --portable --build-cached &&
bash scripts/m36-portable-validation.sh install
```

The new plan must match the exact approved lock, or stop again.
The clean-host runtime and all later gates are still pending.

## Native clean-host installation: passed

Maintainer-supplied build and startup transcripts after the 85bc57f
APT-lock refresh establish successful exact acquisition of 330 Debian
packages and 12 Python wheels (380177575 archive bytes), approved
offline Execution build and fresh CPU installation. The rejected
short administrator password and repeated acquisition did not require
cache deletion or rebuilding Core. The subsequent install and start
both reported outcome=passed, and status transitioned from installed,
stopped and startup_permitted=false to installed, active and
startup_permitted=true. The configuration digest remained
656158f66cc2fe5c3b65ecec357044a81863b94889c4ce7d4da74a68a6f8bf72.

Selected local image IDs:
- inference: c75e56949e9bf0e8ec7ddee7b63c147f69dbc0eeb23636c64485565a9fb4f902
- webui: ea60616d2321ac43e1bc1f04ca36805c96e8c55dc0e0fbc41bb4f1494a5ed1d1
- execution: b90444b00822959f88ce08a73b1e8c2ffbc3dad736ed6bca130df7a8c10e24fd

All three components healthy; authenticated WebUI–Execution, model
inventory access, mounts, security and network verification passed.
Standard five named volumes selected, no previous image selected.
No host policy change reported. CPU mode, NVIDIA not applicable;
actual generation was explicitly not tested. Browser login and
application data persistence are not established by this transcript.
The startup transcript does not independently identify the checkout
commit; the preceding lock refresh and matching build inputs establish
the test context. Continue with lifecycle and package batches without
rebuilding. GHCR distribution remains a proposed release direction,
not implemented or published. No milestone acceptance.

## Portable lifecycle and package validation progress

The native repair, cold backup (portable-backup-1nbioog2) and restart
passed. Four verified fresh restore volumes were published under
token 3d4c8a9c027129d23dfa5fcc, with original data still selected.
Selection initially rejected the restored ollama-state volume due
to a hyphen-sensitive ownership-token parser. a5d485c fixes exact
suffix parsing without weakening the label check; 2cb2c6f adds a
regression. Running the suite on an installed host exposed six
test failures/errors from live XDG installation discovery in mocked
CLI tests; 795cb46 isolates the affected fixtures. The next supplied
transcript starts in the Python build output, so the intervening
lifecycle results and native test count are not independently
established by that transcript.

Portable Python humanize 4.17.0 acquisition and build passed:
slot e1a69507cede6d6e841ea7ec2db2e1ce85b788ce09e5f0629527ed1c93f0b33f,
image 1b7a023ae61ca9f331ea3c00235317e817cc0ea654c63c57498704a23c14941e.
The disposable qualification passed and its container was removed.
Activation passed all runtime probes, actual humanize functionality
passed, and rollback to the original Execution image passed with
backup portable-backup-jy3p59_r. Both Python and APT archive bundles
were disposed with verified receipts retained, no cleanup blockers.
APT tree 2.2.1-1 acquisition, offline build and candidate review
passed: slot d51e0debd4c0f089911b299a67226b590462f5cc01e2976565a63bf8e22fcb9c,
image aa8f8f9f7c09c939d0dbafc49028747bfb8d8b1f30ca04cad6d419fc39a82488.
The operator inadvertently entered the Python slot again at the APT
prompt. Python qualification and activation again passed; the tree
executable was absent as expected for that image. This is not
evidence of failed APT image construction. The active image is
the Python derivative with the original Execution image as previous.
Resume with rollback, exact APT slot activation, actual tree/version
checks, rollback and final status; no reacquisition or rebuild.
803abfb changes the validation helper to derive the candidate slot
from the reviewed acquisition plan and check its ecosystem and
verified identity before prompting for activation approval.
Actual APT runtime, final data persistence, lifecycle transcript and
remaining native gates are still pending.

## Portable APT activation and rollback: passed

At 9e32d58 the maintainer completed the retry using the exact APT
candidate slot d51e0debd4c0f089911b299a67226b590462f5cc01e2976565a63bf8e22fcb9c.
Rollback from the mistakenly reactivated Python derivative passed
(backup portable-backup-s188b5wf). APT disposable qualification
passed, container removed, activation passed all three component
health checks, authenticated WebUI–Execution, mounts, inventory,
security/network checks, no host policy changes reported. Actual
tree v2.2.1 executed and dpkg version equality 2.2.1-1 passed.
Rollback to the original base passed (backup portable-backup-86m6um0o).
The synthetic workspace fixture still contained after-backup.
Both managed package slots retain verified build and disposed
archive receipts, zero archive bytes, zero cache blockers, zero
unknown entries, no unverified stages. The original three images
and five standard volumes are selected, no previous image, active
and startup permitted; configuration digest equals initial install
656158f66cc2fe5c3b65ecec357044a81863b94889c4ce7d4da74a68a6f8bf72.

Native portable Python and APT package flows are accepted as
tested, not independent supply-chain attestation. Actual model
generation remains untested. The omitted earlier regression and
restore-switch/uninstall transcript still needs confirmation.
Core update and image-removal tests, cold restart, and release
distribution remain separate gates. No milestone acceptance or
registry publication.
