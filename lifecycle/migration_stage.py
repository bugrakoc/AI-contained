# SPDX-License-Identifier: GPL-3.0-only
"""Approval-bound fenced configuration staging and pre-start reversal.

No startup, selector publication, data restoration, or host package changes.
The original preparation journal is monotonic, including interrupted stages.
Only this locally reviewed adoption is supported, not a general installer.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from lifecycle import core_build, preview, install_checks, adoption_checks
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_prepare as prep, migration_transaction as tx
from lifecycle import migration_quiescence as quiet, migration_recovery as rec
from lifecycle import migration_volume_backup as vol, migration_activation_preview as activation

Error = cfg.Error
REVIEWED_ACTIVATION = "60e440648f2b98d0808fa268ea08d0478497557d5d49c71298a49d4b3af05350"
INTENT = "stage-intent.json"
COMPLETE = "stage-complete.json"
REVERSE_INTENT = "stage-reversal-intent.json"
REVERSE_COMPLETE = "stage-reversal-complete.json"
STEPS = tx.STEPS[:8]
SOURCES = {u: ("containers/systemd/" + u.removesuffix(".service") + ".container"
               if u in ("ai-contained-inference.service", "ai-contained-webui.service",
                        "ai-contained-execution.service") else "systemd/user/" + u)
           for u in tx.NEW}
GENERATED = {u for u, rel in SOURCES.items() if rel.endswith(".container")}


def source_hashes():
    base = Path(__file__).resolve().parent
    names = ("migration_stage.py", "migration_activation_preview.py", "build_evidence.py",
             "migration_config.py", "migration_guard.py", "migration_prepare.py",
             "migration_quiescence.py", "migration_recovery.py", "migration_transaction.py",
             "migration_commands.py", "migration_volume_backup.py", "migration_archive.py",
             "migration_backup_continue.py", "migration_continue.py", "migration_storage.py",
             "core_build.py", "execution_build.py", "preview.py", "install_checks.py",
             "adoption_checks.py", "adoption_preview.py", "../ai-contained")
    return {name: preview.digest((base / name).read_bytes()) for name in names}


def validate_files(files):
    if set(files) != cfg.NEW:
        raise Error("Unexpected staged configuration paths")
    result = {}
    for rel, item in files.items():
        mode = 0o700 if rel.endswith(".sh") else 0o600
        if set(item) != {"content", "sha256", "mode"} or item["mode"] != format(mode, "04o"):
            raise Error("Unexpected staged configuration record")
        data = item["content"].encode("utf-8")
        if not data or len(data) > cfg.LIMIT or preview.digest(data) != item["sha256"]:
            raise Error("Staged configuration digest mismatch")
        result[rel] = (data, mode)
    return result


def check_native(files):
    """Exact reviewed native units and helper syntax, without running helper."""
    target = files["systemd/user/ai-contained.target"][0]
    ipc = files["systemd/user/ai-contained-ipc.service"][0]
    expected = (preview.TEMPLATES / "ai-contained.target").read_bytes()
    expected_ipc = (preview.TEMPLATES / "ai-contained-ipc.service").read_bytes()
    if target != expected or ipc != expected_ipc:
        raise Error("Native unit differs from reviewed template")
    helper = files["ai-contained/m3/ipc-lifecycle.sh"][0]
    result = subprocess.run(("/usr/bin/bash", "-n"), input=helper, capture_output=True,
                            timeout=30, check=False)
    if result.returncode:
        raise Error("Staged IPC helper syntax invalid")
    return True


def review_for_staging(review, expected=REVIEWED_ACTIVATION):
    """Only the expired temporary NVIDIA permission may be deferred.

    Match the entire accepted review after projecting exactly the known
    hardware-state delta. Never change the live report or claim readiness
    for startup. The fresh STAGE digest includes the actual blocked review.
    """
    if tx.digest_record(review) != review["plan_sha256"]:
        raise Error("Activation review digest mismatch")
    if not review["blockers"] and review["plan_sha256"] == expected:
        return []
    hardware = review["hardware"]
    if (review["mode"] != "nvidia"
            or review["blockers"] != ["NVIDIA host prerequisites not satisfied"]
            or hardware["mode"] != "nvidia"
            or hardware["temporary_xserver_permission_on"] is not False
            or hardware["host_checks_passed"] is not False
            or any(hardware[key] is not True for key in
                   ("cdi_all", "host_gpu_detected", "broad_devices_permission_off"))):
        raise Error("Activation review blocked; only expired temporary GPU permission may be deferred for staging")
    projected = dict(review, blockers=[], hardware=dict(hardware,
                     temporary_xserver_permission_on=True, host_checks_passed=True))
    if tx.digest_record(projected) != expected:
        raise Error("Activation review differs beyond the reviewed temporary GPU permission")
    return ["NVIDIA temporary SELinux GPU permission is off; startup remains blocked"]


def proposal(config, root, mode, query, podman, system_query, legacy_inventory):
    for name in (INTENT, COMPLETE, REVERSE_INTENT, REVERSE_COMPLETE):
        if os.path.lexists(root / name):
            raise Error("Existing staging evidence; inspect rather than replay")
    review = activation.proposal(config, root, mode, query, podman, system_query, legacy_inventory)
    deferred = review_for_staging(review)
    files = validate_files(review["configuration"])
    check_native(files)
    # Verify no target file or unexpected helper directory already exists.
    if os.path.lexists(config / "ai-contained/m3"):
        raise Error("Existing M3 helper directory")
    result = {"schema": 1, "operation": "stage-fenced-configuration",
              "preparation_sha256": review["preparation_sha256"],
              "activation_review_sha256": REVIEWED_ACTIVATION,
              "current_activation_review_sha256": review["plan_sha256"],
              "startup_blockers": deferred,
              "hardware_observed": review["hardware"],
              "configuration": review["configuration"], "mode": mode,
              "source_hashes": source_hashes(), "activation_authorized": False,
              "legacy_sources_retained": True, "retained_network": tx.KEEP,
              "steps": list(STEPS[6:]), "helper_directory_created": True}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def read_stage(root):
    plan = rec.read_plan(root)
    stage = rec.read_json(root / INTENT)
    if (stage.get("operation") != "stage-fenced-configuration"
            or stage.get("activation_authorized") is not False
            or stage.get("preparation_sha256") != plan["plan_sha256"]
            or stage.get("activation_review_sha256") != REVIEWED_ACTIVATION
            or stage.get("plan_sha256") != tx.digest_record(stage)
            or stage.get("steps") != list(STEPS[6:])):
        raise Error("Staging intent mismatch")
    validate_files(stage["configuration"])
    state = tx.Journal(root, plan["plan_sha256"]).read()
    if len(state["completed"]) < 6 or len(state["completed"]) > 8 or (
            state["pending"] is not None and state["pending"] not in STEPS[6:]):
        raise Error("Journal outside pre-start staging boundary")
    return plan, stage, state


def inspect_files(config, stage):
    cfg.safe_dir(config)
    found = {}
    for rel, expected in validate_files(stage["configuration"]).items():
        path = config / rel
        if os.path.lexists(path):
            if cfg.read_file(path) != expected:
                raise Error("Staged file drift: " + rel)
            found[rel] = stage["configuration"][rel]["sha256"]
    helper_dir = config / "ai-contained/m3"
    if os.path.lexists(helper_dir):
        cfg.safe_dir(helper_dir, private=True)
        if {p.name for p in helper_dir.iterdir()} - {"ipc-lifecycle.sh"}:
            raise Error("Unexpected M3 helper directory contents")
    if os.path.lexists(config / "containers/systemd/ai-contained.network"):
        raise Error("Unexpected replacement network source")
    return found


def stopped(config, root, plan, stage, query, podman, legacy_inventory):
    if guard.verify(config) is not None:
        raise Error("Both startup roles must remain blocked")
    prep.loaded_legacy(config, query)
    actual = {rel: cfg.read_file(config / rel) for rel in cfg.OLD}
    if cfg.records(actual) != plan["configuration"]["legacy"]:
        raise Error("Original configuration changed")
    captured = rec.read_json(root / "configuration/receipt.json")
    cfg.verify(root / "configuration", captured)
    if (captured["adoption_preview_sha256"] != plan["adoption_preview_sha256"]
            or {k: captured[k] for k in ("legacy", "staged")} != plan["configuration"]):
        raise Error("Captured configuration changed")
    inspect_files(config, stage)
    inventory = legacy_inventory()
    if (inventory["blockers"] or {k: v["image_id"] for k, v in inventory["records"].items()
                                if "image_id" in v} != plan["legacy_images"]):
        raise Error("Legacy resource identity changed")
    if vol.namespace_digest(podman) != plan["namespace_mapping_sha256"]:
        raise Error("Namespace mapping changed")
    report = quiet.check(query, podman, allow_stopped=plan["approved_stopped_external_ids"])
    if not report["quiescent"]:
        raise Error("Staging is not quiescent")
    return report


def atomic_install(path, data, mode):
    """Exclusive complete file publication; no overwrite and no mode window."""
    cfg.safe_dir(path.parent)
    fd, name = tempfile.mkstemp(prefix=".ai-contained-stage-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, path)
        os.unlink(name)
        cfg.sync_dir(path.parent)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def normalized(text):
    # Compare complete generated directive sequence, excluding only comments
    # and blank lines. No normalization of argument or directive values.
    return "\n".join(line for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith(("#", ";")))


def generated_fragments(config):
    # Regenerate from actual on-disk source directory, no reload, no install.
    # Existing unrelated inputs are not modified; only requested unit output
    # is compared. Unknown generated text is never printed.
    env = dict(os.environ, QUADLET_UNIT_DIRS=str(config / "containers/systemd"))
    result = subprocess.run((install_checks.GENERATOR, "--user", "--dryrun"),
                            env=env, capture_output=True, text=True, timeout=30,
                            check=False, stdin=subprocess.DEVNULL)
    if result.returncode or len(result.stdout) > 8*1024**2:
        raise Error("Effective Quadlet regeneration failed")
    pattern = re.compile(r"(?m)^---[^\n]*?([a-zA-Z0-9_-]+\.service)\s*---\s*$")
    headers = list(pattern.finditer(result.stdout))
    wanted = GENERATED | {tx.KEEP}
    fragments = {}
    for i, match in enumerate(headers):
        unit = match[1]
        if unit in wanted:
            if unit in fragments:
                raise Error("Duplicate regenerated service")
            end = headers[i+1].start() if i+1 < len(headers) else len(result.stdout)
            fragments[unit] = normalized(result.stdout[match.end():end])
    if set(fragments) != wanted:
        raise Error("Regenerated service inventory incomplete")
    return fragments


def verify_dependencies(unit, query):
    known = set(tx.OLD + tx.NEW + (tx.KEEP,))
    props = {key: set(query("show", unit, "-p", key, "--value").split())
             for key in ("Wants", "Requires", "After", "PartOf", "WantedBy", "RequiredBy",
                         "Triggers", "TriggeredBy", "BindsTo", "Conflicts")}
    for key in ("Wants", "Requires", "PartOf", "BindsTo", "Triggers", "TriggeredBy"):
        if props[key] & set(tx.OLD):
            raise Error("Cross-role dependency: " + unit)
    # New stack cannot be started by an unrelated reverse dependency or
    # timer/socket. Explicit start of its target is the approved mechanism.
    if (props["WantedBy"] | props["RequiredBy"]) - set(tx.NEW):
        raise Error("Unexpected reverse startup dependency: " + unit)
    if props["Triggers"] or props["TriggeredBy"]:
        raise Error("Unexpected trigger dependency: " + unit)
    target = "ai-contained.target"
    ipc = "ai-contained-ipc.service"
    inference = "ai-contained-inference.service"
    execution = "ai-contained-execution.service"
    webui = "ai-contained-webui.service"
    required = {}
    if unit == target:
        required = {"Wants": {ipc, inference, execution, webui},
                    "After": {ipc, inference, execution, webui}}
    else:
        required = {"PartOf": {target}}
        if unit in (execution, webui):
            required.update(Requires={ipc}, After={ipc})
        if unit == webui:
            required["Wants"] = {inference, execution}
            required["After"] |= {inference, execution}
        if unit in (inference, webui):
            required.setdefault("Requires", set()).add(tx.KEEP)
            required.setdefault("After", set()).add(tx.KEEP)
    for key, expected in required.items():
        if not expected <= props[key]:
            raise Error("Required effective dependency missing: " + unit + " " + key)
    return {key: {"project_units": sorted(value & known),
                  "other_count": len(value - known)}
            for key, value in props.items()}


def effective(config, stage, query, generate=generated_fragments, verify_native=True):
    if inspect_files(config, stage) != {k: v["sha256"] for k, v in stage["configuration"].items()}:
        raise Error("Incomplete staged configuration")
    guard.verify_loaded(config, query, tx.NEW)
    if guard.verify(config) is not None:
        raise Error("Both roles must remain blocked during staging")
    fragments = generate(config)
    records = {}
    paths = []
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    for unit in (*tx.NEW, tx.KEEP):
        fragment = Path(query("show", unit, "-p", "FragmentPath", "--value"))
        source = query("show", unit, "-p", "SourcePath", "--value") or str(fragment)
        expected = config / (SOURCES[unit] if unit != tx.KEEP else "containers/systemd/ai-contained-m1.network")
        if source != str(expected):
            raise Error("Unexpected effective source: " + unit)
        if query("show", unit, "-p", "NeedDaemonReload", "--value") != "no":
            raise Error("Manager requires reload: " + unit)
        dropins = query("show", unit, "-p", "DropInPaths", "--value").split()
        if unit != tx.KEEP:
            own = str(guard.guard_path(config, unit))
            if dropins.count(own) != 1:
                raise Error("Guard drop-in not loaded exactly once: " + unit)
            dropins.remove(own)
            assertion = query("show", unit, "-p", "Asserts", "--value")
            expected_assertion = str(guard.selector_path(config) / "active/new.permit")
            if expected_assertion not in assertion:
                raise Error("Effective startup assertion not confirmed: " + unit)
        if any(not item["reviewed_policy_matches"] for item in adoption_checks.dropin_summary(" ".join(dropins))):
            raise Error("Unreviewed effective drop-in: " + unit)
        data, _ = cfg.read_file(fragment)
        if unit in fragments:
            if fragment not in {runtime / "systemd" / folder / unit
                                for folder in ("generator", "generator.early", "generator.late")}:
                raise Error("Generated service outside user generator directory: " + unit)
            if normalized(data.decode("utf-8")) != fragments[unit]:
                raise Error("Loaded generated service differs from regenerated policy: " + unit)
        elif fragment != expected or data != stage["configuration"][SOURCES[unit]]["content"].encode():
            raise Error("Native fragment differs from approved source: " + unit)
        enablement = query("show", unit, "-p", "UnitFileState", "--value")
        if unit != tx.KEEP and enablement not in ("static", "generated"):
            raise Error("Unexpected unit enablement: " + unit)
        records[unit] = {"fragment_sha256": preview.digest(data), "source_matches": True,
                         "regeneration_matches": unit in fragments, "enablement": enablement,
                         "startup_assertion_verified": unit != tx.KEEP}
        if unit != tx.KEEP:
            records[unit]["dependencies"] = verify_dependencies(unit, query)
        paths.append(str(fragment))
    if verify_native:
        # All exact source files are installed but fenced. Validate their
        # effective native/generated units, including the retained network.
        result = subprocess.run(("systemd-analyze", "--user", "verify", "--man=no",
                                 "--generators=no", *paths), capture_output=True,
                                text=True, timeout=60, check=False, stdin=subprocess.DEVNULL)
        if result.returncode or result.stderr.strip():
            raise Error("Native/effective systemd verification reported errors or warnings")
    return {"units": records, "native_systemd_verify_passed": verify_native}


def execute(config, root, reviewed, answer, recheck, query, podman, legacy_inventory,
            command, lock=core_build.lock_runtime, verify=effective):
    if (reviewed.get("operation") != "stage-fenced-configuration"
            or reviewed.get("activation_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "STAGE " + reviewed["plan_sha256"]):
        raise Error("Staging not authorized")
    with lock():
        if recheck() != reviewed:
            raise Error("Staging plan changed after approval")
        plan = rec.read_plan(root)
        journal = tx.Journal(root, plan["plan_sha256"])
        activation.require_completed(journal.read())
        cfg.write_exclusive(root / INTENT, json.dumps(reviewed, sort_keys=True).encode())
        files = validate_files(reviewed["configuration"])
        def check():
            stopped(config, root, plan, reviewed, query, podman, legacy_inventory)
            return True
        def install():
            check()
            if inspect_files(config, reviewed) or os.path.lexists(config / "ai-contained/m3"):
                raise Error("Staging collision after approval")
            directory = config / "ai-contained/m3"
            cfg.safe_dir(directory.parent)
            directory.mkdir(mode=0o700)
            cfg.sync_dir(directory.parent)
            # Helper first, generated/native services next, target last.
            for rel in sorted(files, key=lambda x: (not x.endswith(".sh"), x.endswith(".target"), x)):
                check()
                atomic_install(config / rel, *files[rel])
            command("daemon-reload")
        def installed():
            check()
            return inspect_files(config, reviewed) == {k: v["sha256"] for k, v in reviewed["configuration"].items()}
        journal.advance("install_fenced_configuration", install, installed)
        observation = {}
        def verify_step():
            check()
            observation.update(verify(config, reviewed, query))
            check()
        journal.advance("verify_effective_units", verify_step, lambda: installed() and bool(observation))
        result = {"schema": 1, "stage_sha256": reviewed["plan_sha256"], "journal": journal.read(),
                  "effective": observation, "activation_authorized": False}
        cfg.write_exclusive(root / COMPLETE, json.dumps(result, sort_keys=True).encode())
        return result


def reversal_plan(config, root, query, podman, legacy_inventory):
    plan, stage, state = read_stage(root)
    for name in (REVERSE_INTENT, REVERSE_COMPLETE, "activation-intent.json",
                 "recovery-intent.json", "recovery-complete.json"):
        if os.path.lexists(root / name):
            raise Error("Prior recovery/reversal/activation evidence; no replay")
    report = stopped(config, root, plan, stage, query, podman, legacy_inventory)
    found = inspect_files(config, stage)
    if len(state["completed"]) >= 7 and set(found) != cfg.NEW:
        raise Error("Completed staging files unexpectedly missing")
    data = {"schema": 1, "operation": "reverse-fenced-staging",
            "preparation_sha256": plan["plan_sha256"], "stage_sha256": stage["plan_sha256"],
            "journal": state, "files_to_remove": found, "quiescence": report,
            "source_hashes": source_hashes(), "activation_authorized": False,
            "legacy_start_authorized": False}
    data["plan_sha256"] = tx.digest_record(data)
    return data


def reverse(config, root, reviewed, answer, query, podman, legacy_inventory, command,
            lock=core_build.lock_runtime):
    if (reviewed.get("operation") != "reverse-fenced-staging"
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "REVERSE-STAGE " + reviewed["plan_sha256"]):
        raise Error("Stage reversal not authorized")
    with lock():
        if reversal_plan(config, root, query, podman, legacy_inventory) != reviewed:
            raise Error("Stage reversal plan changed")
        plan, stage, state = read_stage(root)
        cfg.write_exclusive(root / REVERSE_INTENT, json.dumps(reviewed, sort_keys=True).encode())
        expected = validate_files(stage["configuration"])
        for rel in sorted(reviewed["files_to_remove"], key=lambda x: (not x.endswith(".target"), x.endswith(".sh"), x)):
            stopped(config, root, plan, stage, query, podman, legacy_inventory)
            path = config / rel
            if cfg.read_file(path) != expected[rel]:
                raise Error("Staged file changed before reversal")
            path.unlink()
            cfg.sync_dir(path.parent)
        helper = config / "ai-contained/m3"
        if os.path.lexists(helper):
            cfg.safe_dir(helper, private=True)
            if any(helper.iterdir()):
                raise Error("Unexpected helper directory content")
            helper.rmdir()
            cfg.sync_dir(helper.parent)
        command("daemon-reload")
        report = stopped(config, root, plan, stage, query, podman, legacy_inventory)
        if inspect_files(config, stage) or any(report["unit_states"][u] !=
                {"load": "not-found", "active": "inactive"} for u in tx.NEW):
            raise Error("Reversal postcondition not verified")
        result = {"schema": 1, "reversal_sha256": reviewed["plan_sha256"], "journal_retained": state,
                  "both_roles_blocked": True, "activation_authorized": False,
                  "legacy_start_authorized": False, "backups_retained": True}
        cfg.write_exclusive(root / REVERSE_COMPLETE, json.dumps(result, sort_keys=True).encode())
        return result
