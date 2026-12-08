# SPDX-License-Identifier: GPL-3.0-only
"""Routine maintenance of the accepted local M3 installation.

Containers are replaceable. Only reviewed component Image directives and
their previous-image comments may change, or reviewed restore mappings.
Data, secrets and migration records are never rewritten. No recovery
journal or auto-resume.
"""
import os
from pathlib import Path
import re
import tempfile

from lifecycle import candidate_qualification as qualification, core_build
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import migration_publication as pub, migration_host_coordinator as coordinator
from lifecycle import migration_host_policy as policy, migration_host_preflight as preflight
from lifecycle import migration_host_storage as storage, migration_runtime as runtime
from lifecycle import migration_guard as guard, migration_transaction as tx
from lifecycle import migration_quiescence as quiet, migration_diagnostics as diagnostic
from lifecycle import migration_switchback, migration_volume_backup as vol, migration_mapping as mapping
from lifecycle import package_operations as ops, preview, install_checks, adoption_checks

Error = cfg.Error
EXEC = "containers/systemd/ai-contained-execution.container"
MARK = b"# AI-contained previous Execution image: "
BASE_MARK = b"# AI-contained selected Execution Core base: "
CORE = {component: "containers/systemd/ai-contained-" + component + ".container"
        for component in ("inference", "webui")}
IMAGE = re.compile(rb"(?m)^Image=(sha256:)?([0-9a-f]{64})$")


def marker(component):
    if component not in ("execution", *CORE):
        raise Error("Unknown image component")
    return b"# AI-contained previous " + component.capitalize().encode() + b" image: "


def component_source(original, image, previous=None, *, component):
    """Only replace an immutable image directive; keep all runtime policy."""
    mark = marker(component)
    if not reg.valid_digest(image) or (previous is not None and
            (not reg.valid_digest(previous) or previous == image)):
        raise Error("Invalid component image selection")
    data, mode = pub.unpack(original)
    if len(IMAGE.findall(data)) != 1 or mark in data or not data.endswith(b"\n"):
        raise Error("Unexpected accepted component source")
    updated = IMAGE.sub(lambda m: b"Image=" + (m[1] or b"") + image.encode(), data)
    if previous is not None:
        updated += mark + previous.encode() + b"\n"
    return pub.record(updated, mode)


def component_selection(original, current, *, component):
    mark = marker(component)
    if current is None:
        raise Error("Component source missing")
    data, _ = pub.unpack(current)
    match = IMAGE.findall(data)
    if len(match) != 1:
        raise Error("Component image directive missing or ambiguous")
    image = match[0][1].decode()
    previous = None
    if mark in data:
        tail = data.splitlines()[-1]
        if not tail.startswith(mark):
            raise Error("Unexpected previous-image metadata")
        previous = tail[len(mark):].decode()
    if component_source(original, image, previous, component=component) != current:
        raise Error("Component configuration differs beyond reviewed image selection")
    return image, previous


def split_execution_base(current):
    """Separate the optional exact, final base marker from image metadata."""
    data, mode = pub.unpack(current)
    if BASE_MARK not in data:
        return current, None
    lines = data.splitlines(keepends=True)
    tail = lines[-1]
    if data.count(BASE_MARK) != 1 or not tail.startswith(BASE_MARK) or not tail.endswith(b"\n"):
        raise Error("Unexpected Execution base metadata")
    base = tail[len(BASE_MARK):-1].decode("ascii")
    if not reg.valid_digest(base):
        raise Error("Invalid Execution base identity")
    return pub.record(b"".join(lines[:-1]), mode), base


def execution_source(original, image, previous=None, *, base=None):
    selected = component_source(original, image, previous, component="execution")
    if base is None:
        return selected
    raw, mode = pub.unpack(original)
    if not reg.valid_digest(base) or base == IMAGE.findall(raw)[0][1].decode():
        raise Error("Invalid or redundant Execution base marker")
    data, _ = pub.unpack(selected)
    return pub.record(data + BASE_MARK + base.encode() + b"\n", mode)


def selection(original, current):
    stripped, base = split_execution_base(current)
    image, previous = component_selection(original, stripped, component="execution")
    if execution_source(original, image, previous, base=base) != current:
        raise Error("Unexpected Execution source metadata")
    return image, previous


def execution_base(plan, actual):
    """Caller must have validated the full sources against the migration."""
    return split_execution_base(actual[EXEC])[1] or plan["candidate_images"]["execution"]


def execution_binding(registry, plan, base, podman):
    """Old receipts keep their legacy format; refreshed ones bind to this migration."""
    if base == plan["candidate_images"]["execution"]:
        return None
    from lifecycle import portable_packages, package_state
    return package_state.portable_binding({
        "identity": plan["id"],
        "base": portable_packages.artifact_base(registry.root.parent.parent, base, podman)})


def verify_execution_base(registry, plan, base, podman):
    if not reg.valid_digest(base):
        raise Error("Select a full immutable Execution Core base ID")
    if base == plan["candidate_images"]["execution"]:
        from lifecycle import candidate_review
        if candidate_review.reviewed_base(podman)[0] != base:
            raise Error("Original Execution base differs from reviewed migration")
        return
    execution_binding(registry, plan, base, podman)
    selected_image(podman, base, base)
    if "io.ai-contained.package-plan" in ops.image_config(podman, base)[1]:
        raise Error("A package derivative cannot be selected as a Core base")


def verify_execution_selection(registry, plan, image, base, podman, cache_root):
    selected_image(podman, image, base)
    if image == base:
        return
    # Managed derivatives must have an exact published owner and slot
    # receipt. Check even on the original base so removing a base marker
    # cannot make a refreshed-base derivative appear historical.
    from lifecycle import cache_ownership
    labels = ops.image_config(podman, image)[1]
    owner = labels.get(cache_ownership.LABEL)
    if owner is None and base == plan["candidate_images"]["execution"]:
        # Preserve pre-ownership historical package compatibility.
        return
    if not isinstance(owner, str) or not cache_ownership.IDENTITY.fullmatch(owner):
        raise Error("Refreshed-base derivative lacks exact ownership label")
    rows, blockers = cache_ownership.records(cache_root, operation_id=owner, receipt_only=True)
    if (blockers or len(rows) != 1 or rows[0]["phase"] != "published"
            or not rows[0]["kind"].endswith("-build") or rows[0]["image_id"] != image):
        raise Error("Refreshed-base derivative ownership differs")
    smoke = qualification.plan(rows[0]["slot"], cache_root, podman,
                               installation=execution_binding(registry, plan, base, podman))
    if smoke["candidate"]["image_id"] != image:
        raise Error("Refreshed-base derivative receipt differs")


def package_context(config, registry, observed, query, podman):
    """Reuse existing base-bound package receipt format, without a new manifest."""
    from lifecycle import package_state, adoption_preview
    state = package_state.mode(observed)
    plan, _, actual, image, _ = baseline(config, registry)
    if observed["transaction"]["reference"] != reg.reference(plan):
        raise Error("Package observation differs from accepted migration")
    base = execution_base(plan, actual)
    verify_execution_base(registry, plan, base, podman)
    verify_execution_selection(registry, plan, image, base, podman, ops.cache_path())
    if package_state.verify(observed, query, podman, image) != state:
        raise Error("Running Execution differs from selected image")
    binding = execution_binding(registry, plan, base, podman)
    if binding is None:
        evidence = {"image_id": base, "plan_sha256": adoption_preview.REVIEWED["execution"][1],
                    "platform": "linux/amd64"}
    else:
        evidence = binding["base"]
        observed = {"installation": binding, "deployment_state": state}
    return observed, {"local_execution_identity_matches": True,
                      "components": {"execution": evidence}}, image


def core_selections(plan, context, actual, volumes):
    original = remapped_sources(context["manifest"]["after"], plan["source_volumes"], volumes)
    return {component: component_selection(original[rel], actual[rel], component=component)
            for component, rel in CORE.items()}


def verify_core_image(registry, plan, component, image, podman):
    if component not in CORE or not reg.valid_digest(image):
        raise Error("Invalid Core image selection")
    if image == plan["candidate_images"][component]:
        # The immutable accepted migration image is already bound to the
        # retained migration evidence; do not require a new artifact receipt.
        if preview.normalize_id(podman("image", "inspect", "--format", "{{.Id}}", image)) != image:
            raise Error("Retained migration Core image missing")
    else:
        from lifecycle import artifacts
        artifacts.read(registry.root.parent.parent, image, component, podman)


def effective_volumes(plan, actual):
    return mapping.source_mapping(pub.components(actual, "new"), "new")


def remapped_sources(files, before, after):
    if before == after:
        return dict(files)
    changes = mapping.remap(pub.components(files, "new"), "new", before, after)
    return dict(files, **{rel: pub.record(text.encode(), pub.unpack(files[rel])[1])
                          for rel, text in changes.items()})


def accepted(registry):
    view = registry.inspect()
    if (not view or view["activation"] is None or view["terminal"] is not None
            or view["journal"]["completed"] != list(tx.STEPS)
            or view["journal"]["pending"] is not None):
        raise Error("Completed M3 migration required")
    ref = view["reference"]
    root = registry.directory(ref)
    if os.path.lexists(root / "rollback-journal.json"):
        raise Error("Migration rollback in progress; use migration tools")
    plan = view["plan"]
    context = coordinator.validate_context(plan, reg.read(root / coordinator.CONTEXT))
    if (reg.read(root / pub.MANIFEST) != context["manifest"]
            or view["activation"]["live_volumes"] != plan["source_volumes"]):
        raise Error("Retained deployment configuration or volume mapping differs")
    return plan, context


def validate_config(registry, plan, context, actual):
    original = context["manifest"]["after"]
    if set(actual) != pub.PATHS or any(actual[rel] is None for rel in cfg.NEW):
        raise Error("M3 configuration absent or incomplete")
    volumes = effective_volumes(plan, actual)
    if volumes != plan["source_volumes"]:
        from lifecycle import manual_restore
        manual_restore.validate_mapping(registry.root.parent, plan, context, volumes)
    original = remapped_sources(original, plan["source_volumes"], volumes)
    if any(actual[rel] != original[rel] for rel in pub.PATHS
           if rel not in {EXEC, *CORE.values()}):
        raise Error("Deployment sources differ outside reviewed image selection")
    for component, rel in CORE.items():
        component_selection(original[rel], actual[rel], component=component)
    return selection(original[EXEC], actual[EXEC])


def baseline(config, registry):
    plan, context = accepted(registry)
    actual = pub.inspect(config)
    image, previous = validate_config(registry, plan, context, actual)
    return plan, context, actual, image, previous


def selected_image(podman, image, base):
    info = core_build.image_info(podman, image)
    if (preview.normalize_id(info["id"]), info["os"], info["arch"]) != (image, "linux", "amd64"):
        raise Error("Selected Execution image unavailable")
    config, labels = ops.image_config(podman, image)
    if config != ops.image_config(podman, base)[0] or labels.get("io.ai-contained.component") != "execution":
        raise Error("Selected Execution image configuration differs")
    if image != base and not reg.valid_digest(labels.get("io.ai-contained.package-plan")):
        raise Error("Selected image is not an Execution package derivative")


def package_image(config, registry, observed, base, podman):
    """Routine builds still derive from the accepted base, not active additions."""
    if observed.get("single_healthy_deployment") is not True:
        return base
    if observed.get("detected_healthy_role") != "new":
        return base
    running = preview.normalize_id(podman("container", "inspect", "--format", "{{.Image}}",
                                          runtime.names_for("new")["execution"]))
    if running == base:
        return base
    try:
        _, _, _, selected, _ = baseline(config, registry)
    except OSError:
        raise Error("Selected Execution configuration unavailable") from None
    if selected != running:
        raise Error("Running Execution differs from selected image")
    selected_image(podman, selected, base)
    return selected


def unit_snapshot(config, query, podman, actual, role, images):
    states = {u: query("show", u, "-p", "ActiveState", "--value") for u in tx.OLD + tx.NEW}
    known = quiet.names(podman("ps", "--all", "--format", "{{.Names}}")) & quiet.KNOWN
    if (any(states[u] != "inactive" for u in tx.OLD) or known - quiet.NEW_CONTAINERS
            or quiet.jobs(query("list-jobs", "--no-legend", "--no-pager", "--plain"))):
        raise Error("Legacy role, foreign project containers or queued jobs block maintenance")
    if any(states[u] not in ("active", "inactive", "failed") for u in tx.NEW):
        raise Error("Deployment is transitioning; retry after it settles")
    if not known and all(states[u] == "inactive" for u in tx.NEW):
        return "stopped"
    # Before stopping anything, verify exact loaded source, guard and stop scope.
    guard.verify_loaded(config, query, tx.NEW)
    for unit in tx.NEW:
        rel = policy.source_path(unit)
        if actual[rel] is None:
            raise Error("Missing expected project unit source")
        if (query("show", unit, "-p", "SourcePath", "--value") or
                query("show", unit, "-p", "FragmentPath", "--value")) != str(config / rel):
            raise Error("Unexpected loaded project source")
        preflight.live_assert(config, unit, "new", permitted=role)
        drops = query("show", unit, "-p", "DropInPaths", "--value").split()
        own = str(guard.guard_path(config, unit))
        if drops.count(own) != 1:
            raise Error("Missing exact startup guard")
        drops.remove(own)
        if any(not d["reviewed_policy_matches"] for d in adoption_checks.dropin_summary(" ".join(drops))):
            raise Error("Unreviewed loaded drop-in")
        policy.stop_scope(unit, query)
    for component, name in runtime.names_for("new").items():
        if name in known and preview.normalize_id(podman("container", "inspect", "--format", "{{.Image}}", name)) != images[component]:
            raise Error("Running project image differs from selected image")
    if (role == "new" and known == quiet.NEW_CONTAINERS and
            all(states[u] == "active" for u in tx.NEW) and
            all(podman("container", "inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}", n)
                == "running healthy" for n in known)):
        return "active"
    return "degraded"


def check_prerequisites(context, operation, podman, system_query):
    # Storage ownership is relevant to every operation; GPU availability
    # is not a prerequisite for safely stopping or archiving data.
    if vol.namespace_digest(podman) != context["namespace"]:
        raise Error("Rootless Podman UID/GID namespace mapping differs from accepted deployment")
    if operation in ("stop", "backup"):
        return
    hardware, blockers = install_checks.hardware(system_query, context["mode"])
    if blockers:
        fields = ("cdi_all", "host_gpu_detected", "temporary_xserver_permission_on",
                  "broad_devices_permission_off")
        failed = [key for key in fields if hardware.get(key) is False]
        raise Error("NVIDIA startup prerequisites not satisfied: " +
                    (", ".join(failed) if failed else "; ".join(blockers)))


def review(config, registry, operation, slot, cache_root, query, podman, system_query,
           *, component="execution", update_image=None):
    if component not in ("execution", *CORE):
        raise Error("Select an explicit component")
    if component != "execution" and operation not in ("update", "rollback-image"):
        raise Error("Component selection applies only to image maintenance")
    plan, context, actual, image, previous = baseline(config, registry)
    role = guard.verify(config)
    if role not in ("new", None):
        raise Error("Legacy role permitted; use migration tools")
    check_prerequisites(context, operation, podman, system_query)
    if not set(context["secret_names"]) <= quiet.names(podman("secret", "ls", "--format", "{{.Name}}")):
        raise Error("Retained secret identities missing")
    volumes = effective_volumes(plan, actual)
    if volumes != plan["source_volumes"]:
        from lifecycle import manual_restore
        current_token = volumes["workspace"].split("-")[-2]
        manual_restore.review_selection(registry.root.parent, current_token, plan, context, podman)
    if not set(volumes.values()) <= quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
        raise Error("Retained volume identities missing")
    original_base = plan["candidate_images"]["execution"]
    base = execution_base(plan, actual)
    target_base = base
    core = core_selections(plan, context, actual, volumes)
    images = dict(plan["candidate_images"], execution=image)
    images.update({name: pair[0] for name, pair in core.items()})
    previous_images = dict(execution=previous, **{name: pair[1] for name, pair in core.items()})
    for name in CORE:
        verify_core_image(registry, plan, name, images[name], podman)
    state = unit_snapshot(config, query, podman, actual, role, images)
    fallback = (operation == "rollback-image" and component == "execution"
                or (operation == "activate" and slot == "base"))
    if not fallback or state != "stopped":
        verify_execution_base(registry, plan, base, podman)
        verify_execution_selection(registry, plan, image, base, podman, cache_root)
    target, prior, smoke = image, previous, None
    target_volumes, restore_record = volumes, None
    target_images, next_previous_images = dict(images), dict(previous_images)
    execution_switch = component == "execution" and (
        operation == "update" or (operation == "rollback-image" and image == base))
    core_switch = component in CORE or execution_switch
    if execution_switch:
        if state == "degraded":
            raise Error("Stop or repair degraded deployment before Core image switching")
        if image != base:
            raise Error("Activate the selected Execution base before a Core update")
        if operation == "update":
            target = update_image
            prior = None if target == original_base else image
        else:
            target = previous or original_base
            prior = None
        if target == image:
            raise Error("No different Execution Core base selected")
        verify_execution_base(registry, plan, target, podman)
        target_base = target
    elif component in CORE:
        if state == "degraded":
            raise Error("Stop or repair degraded deployment before Core image switching")
        original = plan["candidate_images"][component]
        if operation == "update":
            chosen = update_image
            next_previous = None if chosen == original else images[component]
            if chosen == images[component] and not (chosen == original and previous_images[component] is not None):
                raise Error("Image already selected")
        else:
            chosen = previous_images[component] or original
            next_previous = None
            if chosen == images[component]:
                raise Error("No previous Core image to restore")
        verify_core_image(registry, plan, component, chosen, podman)
        target_images[component] = chosen
        next_previous_images[component] = next_previous
    elif operation == "activate":
        if state == "degraded":
            raise Error("Stop or repair degraded deployment before activation")
        if state == "stopped" and image != base and slot != "base":
            raise Error("Start and validate the current derivative before replacing it")
        if slot == "base":
            target = base
        else:
            binding = execution_binding(registry, plan, base, podman)
            smoke = qualification.plan(slot, cache_root, podman, installation=binding)
            target = smoke["candidate"]["image_id"]
        if target == image and not (slot == "base" and previous is not None and base == original_base):
            raise Error("Image already selected; use start or repair")
        # Reset to the selected Core base, not necessarily the migration
        # original; the one-step previous-image pointer is consumed.
        prior = None if slot == "base" else image
    elif operation == "rollback-image":
        target = previous or base
        if target == image:
            raise Error("No previous Execution image to restore")
        prior = None
    elif operation == "select-restore":
        from lifecycle import manual_restore
        target_volumes, restore_record = manual_restore.review_selection(
            registry.root.parent, slot, plan, context, podman)
        if target_volumes == volumes:
            raise Error("Data mapping already selected")
    elif operation == "start":
        if state != "stopped":
            raise Error("Start requires stopped deployment; use repair if degraded")
    elif operation not in ("stop", "repair", "backup"):
        raise Error("Unsupported maintenance operation")
    verify_execution_base(registry, plan, target_base, podman)
    verify_execution_selection(registry, plan, target, target_base, podman, cache_root)
    target_images["execution"] = target
    next_previous_images["execution"] = prior
    return ops.seal({"schema": 1, "operation": operation, "transaction": reg.reference(plan),
                     "component": component, "images": images, "previous_images": previous_images,
                     "target_images": target_images, "target_previous_images": next_previous_images,
                     "execution_base": base, "target_execution_base": target_base,
                     "backup_before_switch": core_switch,
                     "deployment_state": state, "permitted_role": role, "current_image": image,
                     "previous_image": previous, "target_image": target, "next_previous_image": prior,
                     "volumes": volumes, "target_volumes": target_volumes,
                     "restore_record": restore_record, "mode": context["mode"],
                     "configuration_sha256": core_build.canonical(actual),
                     "candidate_smoke": smoke, "network_downloads": False,
                     "persistent_data_deletion": False, "starts_deployment": operation not in ("stop", "backup"),
                     "backup_scope": list(vol.KEYS) if operation == "backup" or core_switch else []})


def create_backup(root, plan, context, actual, images, podman, stopped, *, volumes=None):
    """One verified archive per writable volume; no restored duplicate."""
    cfg.safe_dir(root, private=True)
    directory = Path(tempfile.mkdtemp(prefix="manual-backup-", dir=root))
    cfg.sync_dir(root)
    try:
        volumes = plan["source_volumes"] if volumes is None else volumes
        # The archive adapter needs a valid plan for scoped source paths,
        # not a new historical migration record.
        archive_plan = plan if volumes == plan["source_volumes"] else reg.plan(
            plan["id"], plan["predecessor"], volumes, plan["candidate_images"], plan["source_hashes"])
        archive = storage.Storage(directory, archive_plan, podman, stopped, context["namespace"])
        if archive.create_archives() is not True:
            raise Error("Backup verification failed")
        reg.write(directory / "backup.json", {"schema": 1, "transaction": reg.reference(plan),
            "volumes": volumes, "images": images, "mode": context["mode"],
            "namespace": context["namespace"], "configuration": actual,
            "archives": archive.backups.receipts, "models_and_secrets_archived": False})
        return str(directory)
    except BaseException as error:
        diagnostic.note(error, "Incomplete backup retained: " + str(directory) + "; do not restore it")
        raise


def run(config, registry, operation, slot, cache_root, query, podman, system_query,
        exists, host_check, ask, show, *, apply=False, interactive=False,
        lock=diagnostic.lock_runtime, manager_factory=policy.Manager,
        verify_policy=policy.verify, validate_runtime=runtime.validate,
        component="execution", update_image=None):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        return review(config, registry, operation, slot, cache_root, query, podman, system_query,
                      component=component, update_image=update_image)
    with lock():
        reviewed = current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed, operation.upper(), ask, show, interactive=interactive)
    with lock():
        if current() != reviewed:
            raise Error("Maintenance plan changed after approval")
        plan, context, actual, image, previous = baseline(config, registry)
        volumes = effective_volumes(plan, actual)
        target_volumes = reviewed.get("target_volumes", volumes)
        original = remapped_sources(context["manifest"]["after"], plan["source_volumes"], target_volumes)
        target = reviewed["target_image"]
        desired = remapped_sources(actual, volumes, target_volumes)
        target_base = reviewed.get("target_execution_base", plan["candidate_images"]["execution"])
        desired[EXEC] = execution_source(original[EXEC], target, reviewed["next_previous_image"],
            base=None if target_base == plan["candidate_images"]["execution"] else target_base)
        for name, rel in CORE.items():
            desired[rel] = component_source(original[rel], reviewed["target_images"][name],
                                             reviewed["target_previous_images"][name], component=name)
        if reviewed["candidate_smoke"] is not None:
            if qualification.smoke(reviewed["candidate_smoke"], podman, exists, show):
                raise Error("Disposable candidate smoke failed; deployment unchanged")
            if current() != reviewed:
                raise Error("Maintenance plan changed during disposable smoke")
        root = registry.root.parent
        manager = manager_factory(root, config, query)
        ids = context["approved_ids"]
        def stopped():
            return storage.stopped(config, query, podman, plan, ids, allow_inactive_network=True)
        def replace(before, after):
            # Only exact reviewed component sources can change. Both
            # roles stay fenced for the entire multi-file data switch.
            observed = pub.inspect(config)
            if any(observed[rel] not in (before[rel], after[rel]) for rel in before):
                raise Error("Unknown source bytes; refuse replacement")
            for rel in sorted(before):
                if before[rel] == after[rel] or observed[rel] == after[rel]:
                    continue
                if stopped() is not True or pub.inspect(config) != observed:
                    raise Error("Source changed or deployment not stopped")
                raw, mode = pub.unpack(observed[rel])
                data, new_mode = pub.unpack(after[rel])
                if rel not in {policy.source_path(u) for u in tx.NEW if u.endswith(".service") and u != "ai-contained-ipc.service"} or new_mode != mode:
                    raise Error("Unexpected source change")
                migration_switchback.replace_exact(config / rel, raw, mode, data)
                observed[rel] = after[rel]
            if pub.inspect(config) != after:
                raise Error("Configuration replacement incomplete")
        try:
            manager.fence_existing()
            if reviewed["deployment_state"] != "stopped":
                manager.stop_role(tx.NEW)
            stopped()
            if operation == "select-restore":
                from lifecycle import manual_restore
                manual_restore.verify_selection(registry.root.parent, plan, context, target_volumes,
                                                reviewed["restore_record"], podman)
            backup_path = None
            if reviewed["backup_before_switch"]:
                manager.command("daemon-reload")
                if verify_policy(config, actual, query, check=stopped, allow_inactive_network=True).get("passed") is not True:
                    raise Error("Current effective unit policy verification failed")
                backup_path = create_backup(root, plan, context, actual,
                                            reviewed["images"], podman, stopped, volumes=volumes)
                if stopped() is not True or pub.inspect(config) != actual:
                    raise Error("Deployment changed during backup")
            if desired != actual:
                replace(actual, desired)
            # A fresh reload also handles an interrupted prior atomic selection.
            manager.command("daemon-reload")
            if verify_policy(config, desired, query, check=stopped, allow_inactive_network=True).get("passed") is not True:
                raise Error("Effective unit policy verification failed")
            if operation == "backup":
                backup_path = create_backup(root, plan, context, actual,
                    reviewed["images"], podman, stopped, volumes=volumes)
            if manager.permit("new", stopped) is not True:
                raise Error("New role permission not established")
            if operation not in ("stop", "backup"):
                manager.command("start", tx.NEW[0])
                report = validate_runtime(config, root, "new", reviewed["target_images"], target_volumes,
                    query, podman, {"approved_stopped_external_ids": ids},
                    protected_volumes=storage.protected_names(podman, plan), mode=context["mode"])
                if report.get("passed") is not True or pub.inspect(config) != desired:
                    raise Error("Runtime validation failed")
            else:
                report = {"passed": True, "deployment_state": "stopped"}
                if backup_path is not None:
                    report["backup_path"] = backup_path
        except BaseException as error:
            # Abort, do not resume or auto-start a fallback. If safe, restore
            # only the original source; no data restore or resource deletion.
            try:
                manager.fence_existing()
                if any(query("show", u, "-p", "ActiveState", "--value") != "inactive" for u in tx.NEW):
                    manager.stop_role(tx.NEW)
                stopped()
                if desired != actual:
                    replace(desired, actual)
                    manager.command("daemon-reload")
                diagnostic.note(error, "Deployment stopped and fenced; persistent data retained. Retry with start or rollback-image.")
            except BaseException as failure:
                diagnostic.note(error, "Containment incomplete: " + diagnostic.detail(failure))
            raise
        show({"operation": operation, "outcome": "passed",
              "execution_image": target, "previous_image": reviewed["next_previous_image"],
              "component": reviewed["component"], "images": reviewed["target_images"],
              "execution_base": target_base,
              "previous_images": reviewed["target_previous_images"], "backup_path": backup_path,
              "deployment_state": "stopped" if operation in ("stop", "backup") else "active",
              "runtime": report, "volumes": target_volumes, "persistent_data_preserved": True,
              "host_policy_changed": False})
        return 0
