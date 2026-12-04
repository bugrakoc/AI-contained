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
