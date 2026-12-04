# SPDX-License-Identifier: GPL-3.0-only
"""Controlled rollback to the independently verified reserve.
Original data and archives are never overwritten. Failed publication leaves
both roles fenced; never guess at an unfamiliar partial configuration."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_stage as stage, migration_prepare as prep
from lifecycle import migration_recovery as rec, migration_transaction as tx
from lifecycle import migration_reserve as reserve, migration_quiescence as quiet
from lifecycle import migration_volume_backup as vol, migration_rollback as rollback
from lifecycle import migration_runtime as runtime, install_checks, adoption_preview as adoption
from lifecycle import migration_staged_activation as staged_activation

Error = cfg.Error
INTENT = "rollback-publication-intent.json"
COMPLETE = "rollback-publication-complete.json"


def sources_match(config, preparation, mapped=None):
    expected = dict(preparation["configuration"]["legacy"])
    if mapped is not None:
        for rel, item in mapped.items():
            expected[rel] = {"sha256": item["sha256"], "mode": item["mode"]}
    actual = cfg.records({rel: cfg.read_file(config / rel) for rel in cfg.OLD})
    if actual != expected:
        raise Error("Legacy configuration differs from exact reviewed mapping")


def replace_exact(path, original, mode, data):
    if cfg.read_file(path) != (original, mode):
        raise Error("Legacy source changed before replacement")
    fd, name = tempfile.mkstemp(prefix=".ai-contained-rollback-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if cfg.read_file(path) != (original, mode):
            raise Error("Legacy source changed during replacement")
        os.replace(name, path)
        cfg.sync_dir(path.parent)
        if cfg.read_file(path) != (data, mode):
            raise Error("Legacy replacement failed verification")
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def staged_record(root, preparation):
    staged = rec.read_json(root / stage.INTENT)
    if (staged.get("plan_sha256") != stage.REVIEWED_STAGE
            or tx.digest_record(staged) != stage.REVIEWED_STAGE
            or staged.get("preparation_sha256") != preparation["plan_sha256"]):
        raise Error("Original stage intent changed")
    stage.validate_files(staged["configuration"])
    return staged


def proposal(config, root, query, podman, system_query):
    preparation = rec.read_plan(root)
    state = tx.Journal(root, preparation["plan_sha256"]).read()
    activation = rec.read_json(root / "activation-intent.json")
    if (activation.get("operation") != "review-controlled-activation"
            or tx.digest_record(activation) != activation.get("plan_sha256")
            or activation.get("preparation_sha256") != preparation["plan_sha256"]
            or activation.get("reserve", {}).get("rehearsal_sha256") != reserve.REVIEWED_REHEARSAL
            or activation.get("blockers") != [] or activation.get("implementation_blockers") != []
            or state["completed"][:8] != list(tx.STEPS[:8])):
        raise Error("No matching controlled activation to roll back")
    for name in (INTENT, COMPLETE, stage.REVERSE_INTENT, stage.REVERSE_COMPLETE,
                 "recovery-intent.json", "recovery-complete.json"):
        if os.path.lexists(root / name):
            raise Error("Prior rollback/reversal exists; inspect retained state")
    staged = staged_record(root, preparation)
    if guard.verify(config) not in (None, "new"):
        raise Error("Legacy is already permitted")
    sources_match(config, preparation)
    if stage.inspect_files(config, staged) != {k:v["sha256"] for k,v in staged["configuration"].items()}:
        raise Error("M3 source changed")
    prep.loaded_legacy(config, query)
    guard.verify_loaded(config, query, tx.NEW)
    intent, complete = reserve.read_reserve(root, preparation)
    if (activation["reserve"]["reserve"] != complete["restored"]
            or activation["reserve"]["mapped_source_hashes"] != {
                k:v["sha256"] for k,v in intent["mapped_legacy_sources"].items()}):
        raise Error("Activation rollback reserve identity changed")
    for component, image in preparation["legacy_images"].items():
        if cfg.preview.normalize_id(podman("image", "inspect", "--format", "{{.Id}}", image)) != image:
            raise Error("Legacy image unavailable: " + component)
    if not set(preparation["retained_secret_names"]) <= set(podman("secret", "ls", "--format", "{{.Name}}").splitlines()):
        raise Error("Retained secret names changed")
    if vol.namespace_digest(podman) != preparation["namespace_mapping_sha256"]:
        raise Error("Namespace mapping changed")
    hardware, blockers = install_checks.hardware(system_query, staged["mode"])
    result = {"schema": 1, "operation": "rollback-to-verified-reserve",
              "preparation_sha256": preparation["plan_sha256"], "activation_sha256": activation["plan_sha256"],
              "journal": state, "stage_sha256": staged["plan_sha256"], "role": guard.verify(config),
              "reserve_sha256": reserve.REVIEWED_REHEARSAL, "volumes": intent["fresh_volumes"],
              "mapped_source_hashes": {k:v["sha256"] for k,v in intent["mapped_legacy_sources"].items()},
              "legacy_images": preparation["legacy_images"], "hardware": hardware, "blockers": blockers,
              "originals_preserved": True, "legacy_start_authorized": False,
              "source_sha256": cfg.preview.digest(Path(__file__).read_bytes())}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def generated_legacy(config, wanted):
    env = dict(os.environ, QUADLET_UNIT_DIRS=str(config / "containers/systemd"))
    result = subprocess.run((install_checks.GENERATOR, "--user", "--dryrun"), env=env,
                            capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    if result.returncode or len(result.stdout) > 8*1024**2:
        raise Error("Rollback Quadlet regeneration failed")
    pattern = re.compile(r"(?m)^---[^\n]*?([a-zA-Z0-9_-]+\.service)\s*---\s*$")
    headers = list(pattern.finditer(result.stdout))
    found = {}
    for i, match in enumerate(headers):
        if match[1] in wanted:
            if match[1] in found:
                raise Error("Duplicate rollback generated unit")
            end = headers[i+1].start() if i+1 < len(headers) else len(result.stdout)
            found[match[1]] = stage.normalized(result.stdout[match.end():end])
    if set(found) != wanted:
        raise Error("Incomplete rollback generated unit inventory")
    return found


def match_generated(config, loaded, generate=generated_legacy, attempts=48):
    # A bounded exact-match search per unit tolerates nondeterministic order
    # without globally sorting arguments or accepting unknown options.
    wanted = set(loaded)
    pending = set(wanted)
    for _ in range(attempts):
        generated = generate(config, wanted)
        pending = {u for u in pending if loaded[u] != generated[u]}
        if not pending:
            return True
    raise Error("Rollback generated fragment comparison failed: " + ", ".join(sorted(pending)))


def verify_effective(config, query):
    if guard.verify(config) is not None:
        raise Error("Rollback effective verification requires both roles blocked")
    prep.loaded_legacy(config, query)
    guard.verify_loaded(config, query, tx.NEW)
    for unit in tx.OLD + tx.NEW:
        role = "legacy" if unit in tx.OLD else "new"
        stage.assert_loaded(config, unit, role)
        paths = query("show", unit, "-p", "DropInPaths", "--value").split()
        own = str(guard.guard_path(config, unit))
        if paths.count(own) != 1:
            raise Error("Unexpected guard drop-in count")
        paths.remove(own)
        if any(not d["reviewed_policy_matches"] for d in stage.adoption_checks.dropin_summary(" ".join(paths))):
            raise Error("Unexpected rollback effective drop-in")
        if query("show", unit, "-p", "UnitFileState", "--value") not in ("static","generated"):
            raise Error("Unexpected deployment enablement")
        if any(set(query("show", unit, "-p", p, "--value").split()) & set(tx.NEW if role=="legacy" else tx.OLD)
               for p in ("Wants","Requires","PartOf","BindsTo","Triggers","TriggeredBy")):
            raise Error("Unexpected cross-role dependency")
    if any(not d["reviewed_policy_matches"] for d in stage.adoption_checks.dropin_summary(
            query("show", tx.KEEP, "-p", "DropInPaths", "--value"))):
        raise Error("Unexpected retained network drop-in")
    target = "ai-contained-m2.target"
    if not (quiet.ACTIVE_LEGACY - {target}) <= set(query("show", target, "-p", "Wants", "--value").split()):
        raise Error("Legacy target startup dependencies missing")
    generated = {u for u in tx.OLD if u.endswith(".service") and not u.endswith("-ipc.service")} | {tx.KEEP}
    loaded = {}
    paths = []
    directory = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd"
    for unit in tx.OLD + tx.NEW + (tx.KEEP,):
        path = Path(query("show", unit, "-p", "FragmentPath", "--value"))
        source = query("show", unit, "-p", "SourcePath", "--value") or str(path)
        if unit in generated or unit in stage.GENERATED:
            if path not in {directory / d / unit for d in ("generator","generator.early","generator.late")}:
                raise Error("Unexpected generated rollback fragment location")
            rel = ("containers/systemd/ai-contained-m1.network" if unit == tx.KEEP else
                   "containers/systemd/" + unit.removesuffix(".service") + ".container")
            if source != str(config / rel):
                raise Error("Unexpected generated rollback source path")
            if unit in generated:
                loaded[unit] = stage.normalized(cfg.read_file(path)[0].decode("utf-8"))
        elif path != config / "systemd/user" / unit or source != str(path):
            raise Error("Unexpected native rollback fragment path")
        if query("show", unit, "-p", "NeedDaemonReload", "--value") != "no":
            raise Error("Rollback manager requires reload")
        paths.append(str(path))
    match_generated(config, loaded)
    result = subprocess.run(("systemd-analyze","--user","verify","--man=no","--generators=no",*paths),
                            capture_output=True,text=True,timeout=60,stdin=subprocess.DEVNULL)
    if result.returncode or result.stderr.strip():
        raise Error("Rollback native systemd verification failed")
    return True


def execute(config, root, reviewed, answer, query, podman, system_query, command,
            *, lock=cfg.core_build.lock_runtime, validate=runtime.validate):
    if (reviewed.get("operation") != "rollback-to-verified-reserve"
            or reviewed.get("blockers") != []
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "ROLLBACK " + reviewed["plan_sha256"]):
        raise Error("Rollback not authorized or hardware prerequisites incomplete")
    with lock():
        if proposal(config, root, query, podman, system_query) != reviewed:
            raise Error("Rollback plan changed after approval")
        preparation = rec.read_plan(root)
        staged = staged_record(root, preparation)
        intent, _ = reserve.read_reserve(root, preparation)
        mapped = intent["mapped_legacy_sources"]
        def observe():
            return quiet.check(query, podman, allow_stopped=preparation["approved_stopped_external_ids"])
        def stopped():
            return (guard.verify(config) is None and observe()["quiescent"]
                    and vol.namespace_digest(podman) == preparation["namespace_mapping_sha256"])
        cfg.write_exclusive(root / INTENT, json.dumps(reviewed, sort_keys=True).encode())
        try:
            rollback.contain(config, command, observe)
            sources_match(config, preparation)
            reserve.verify_reserve(root, preparation, podman, stopped)
            generation = reserve.generation_review(root, preparation)
            if not generation["passed"]:
                raise Error("Rollback mapping generation incomplete")
            for rel, item in sorted(mapped.items()):
                if not stopped():
                    raise Error("Rollback stopped state lost")
                original, _ = cfg.read_file(root / "configuration/legacy" / rel, private=True)
                if cfg.preview.digest(original) != item["original_sha256"]:
                    raise Error("Captured original source changed")
                replace_exact(config / rel, original, int(item["mode"],8), item["content"].encode("utf-8"))
            sources_match(config, preparation, mapped)
            command("daemon-reload")
            verify_effective(config, query)
            reserve.verify_reserve(root, preparation, podman, stopped)
            if stage.inspect_files(config, staged) != {k:v["sha256"] for k,v in staged["configuration"].items()}:
                raise Error("M3 configuration changed during rollback")
            if install_checks.hardware(system_query, staged["mode"])[1]:
                raise Error("GPU prerequisite changed before legacy startup")
            guard.permit(config, "legacy", stopped)
            command("start", "ai-contained-m2.target")
            volumes = dict(adoption.VOLUMES, **intent["fresh_volumes"])
            evidence = validate(config, root, "legacy", preparation["legacy_images"], volumes, query, podman, preparation)
            if evidence.get("passed") is not True:
                raise Error("Legacy rollback runtime not validated")
            result = {"schema":1,"rollback_sha256":reviewed["plan_sha256"],"runtime":evidence,
                      "original_volumes_retained":True,"reserve_now_legacy_data":True,
                      "migration_retry_requires_new_transaction":True}
            cfg.write_exclusive(root / COMPLETE, json.dumps(result,sort_keys=True).encode())
            return result
        except BaseException:
            # No automatic switch back to M3. The reserve may now contain
            # legacy writes, so do not re-extract or reuse its old receipt.
            guard.block_all(config)
            failures = []
            for units in (tx.NEW, tx.OLD):
                try:
                    command("stop", *units)
                except BaseException:
                    failures.append(units[0])
            report = observe()
            if failures or not report["quiescent"]:
                raise Error("Rollback containment incomplete; both roles blocked")
            cfg.write_exclusive(root / "rollback-containment-complete.json", json.dumps({
                "schema": 1, "rollback_sha256": reviewed["plan_sha256"],
                "quiescence": report, "reserve_writes_possible": True,
                "originals_retained": True}, sort_keys=True).encode())
            raise
