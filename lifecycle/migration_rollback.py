# SPDX-License-Identifier: GPL-3.0-only
"""Rollback primitives for staged adoption.

No legacy startup or live configuration replacement in this module.
Mutation adapters are internal until activation/rollback are integrated.
Callers must hold the lifecycle lock and persist approval/intent before
stopping anything; restore targets must be newly created empty volumes.
"""
import json
import os
from pathlib import Path
from lifecycle import adoption_preview as adoption, backup_preview as bp
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_transaction as tx, migration_recovery as rec
from lifecycle import migration_volume_backup as vol
from lifecycle import migration_quiescence as quiet, migration_stage as stage
from lifecycle import migration_commands, migration_staged_activation as staged_activation

Error = cfg.Error
LABEL = "io.ai-contained.migration-rollback"


def contain(config, command, observe, role=guard.verify, fence=guard.block_all):
    """Stop only the new deployment. Caller has recorded containment intent.

    A failed stop is never treated as quiescence; preserve pending journal,
    original volumes and backup evidence. No old-role permit is published.
    """
    if role(config) not in (None, "new"):
        raise Error("Refusing containment of a permitted legacy deployment")
    fence(config)
    if role(config) is not None:
        raise Error("Both roles must be fenced before stopping M3")
    command("stop", *tx.NEW)
    report = observe()
    if (role(config) is not None or report.get("quiescent") is not True
            or report.get("queued_units") != []
            or report.get("known_containers_present") != []
            or any(report["named_volume_consumer_counts"].values())):
        raise Error("Containment not verified; no rollback or restart authorized")
    return report


def volume_names(token):
    if not isinstance(token, str) or not tx.preview.ID.fullmatch(token):
        raise Error("Invalid rollback identity")
    return {key: "ai-contained-m3-rollback-" + token[:24] + "-" + key
            for key in vol.KEYS}


def remap_sources(original, names):
    """Amend only exact named-volume source fields in three legacy Quadlets.

    Keep the immutable old image, mount destination/options, secrets,
    security policy and every other byte. Read-only models stay in place.
    """
    if set(names) != set(vol.KEYS) or len(set(names.values())) != len(names):
        raise Error("Unexpected rollback volume mapping")
    if set(names.values()) & set(adoption.VOLUMES.values()):
        raise Error("Rollback target overlaps original volume")
    expected = {"containers/systemd/" + adoption.NAMES[c] + ".container": c
                for c in adoption.NAMES}
    if set(original) != set(expected):
        raise Error("Unexpected legacy rollback source inventory")
    result = {}
    seen = set()
    for rel, component in expected.items():
        raw, mode = original[rel]
        data = raw.decode("utf-8")
        for key, (dest, writable) in adoption.MOUNTS[component].items():
            old = "Volume=" + adoption.VOLUMES[key] + ":" + dest
            # Require exactly one whole source/destination directive, not
            # an arbitrary substring or occurrence in a comment/command.
            matches = [line for line in data.splitlines()
                       if line == old or line.startswith(old + ":")]
            if len(matches) != 1:
                raise Error("Unexpected legacy volume directive: " + key)
            if writable:
                line = matches[0]
                new = line.replace("Volume=" + adoption.VOLUMES[key] + ":",
                                   "Volume=" + names[key] + ":", 1)
                data = data.replace(line + "\n", new + "\n", 1)
                if new + "\n" not in data or line + "\n" in data:
                    raise Error("Legacy rollback source amendment failed")
                seen.add(key)
        result[rel] = {"content": data, "mode": format(mode, "04o"),
                       "sha256": cfg.preview.digest(data.encode("utf-8")),
                       "original_sha256": cfg.preview.digest(raw)}
    if seen != set(vol.KEYS):
        raise Error("Incomplete rollback volume mapping")
    return result


def plan(root, preparation, review, activation_sha=None):
    """Construct a private, exact recovery proposal from reviewed evidence.

    Before activation this is a rehearsal only, and never authorizes writes.
    The future post-activation coordinator supplies the actual activation
    intent digest, after containment and fresh receipt checks.
    """
    if (review.get("preparation_sha256") != preparation["plan_sha256"]
            or tx.digest_record(review) != review.get("plan_sha256")
            or review.get("backups", {}).get("all_originals_and_disposable_restores_verified") is not True):
        raise Error("Rollback basis not verified")
    basis = {"preparation_sha256": preparation["plan_sha256"],
             "review_sha256": review["plan_sha256"], "activation_sha256": activation_sha}
    token = cfg.core_build.canonical(basis)
    names = volume_names(token)
    source_files = {}
    for component, name in adoption.NAMES.items():
        rel = "containers/systemd/" + name + ".container"
        raw, _ = cfg.read_file(root / "configuration/legacy" / rel, private=True)
        original = preparation["configuration"]["legacy"][rel]
        if cfg.preview.digest(raw) != original["sha256"]:
            raise Error("Captured legacy source drift: " + rel)
        source_files[rel] = (raw, int(original["mode"], 8))
    mapped = remap_sources(source_files, names)
    receipts = review["backups"]["archive_receipts"]
    if set(receipts) != set(vol.KEYS):
        raise Error("Incomplete rollback archive set")
    result = {"schema": 1, "operation": "prepare-fresh-rollback-volumes",
              **basis, "rollback_identity": token, "namespace_mapping_sha256": preparation["namespace_mapping_sha256"],
              "fresh_volumes": names, "archive_receipts": receipts,
              "verified_disposable_restores": review["backups"]["restore_receipt"],
              "mapped_legacy_sources": mapped,
              "archive_logical_bytes": sum(x["logical_bytes"] for x in receipts.values()),
              "originals_preserved": True, "legacy_start_authorized": False,
              "restore_authorized": False, "rehearsal_only": activation_sha is None}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def restore_fresh(root, reviewed, answer, podman, check, *, rehearsal=False):
    """Internal approved restore adapter; no live source publication.

    Caller holds lock, revalidates plan and post-containment state, supplies
    narrowly scoped Podman adapter and check that verifies both role fences,
    original/configuration identity, absence of consumers and mapping.
    Original source data can differ from pre-migration backup; do not
    compare it to that backup or restore into it. Keep it in place.
    """
    verb = "REHEARSE-ROLLBACK" if rehearsal else "RESTORE-ROLLBACK"
    if (reviewed.get("operation") != "prepare-fresh-rollback-volumes"
            or reviewed.get("rehearsal_only") is not rehearsal
            or (reviewed.get("activation_sha256") is None) != rehearsal
            or reviewed.get("legacy_start_authorized") is not False
            or reviewed.get("restore_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != verb + " " + reviewed["plan_sha256"]):
        raise Error("Fresh rollback restoration not authorized")
    token = reviewed["rollback_identity"]
    names = volume_names(token)
    if names != reviewed["fresh_volumes"]:
        raise Error("Rollback target identity mismatch")
    cfg.safe_dir(root, private=True)
    destination = root / ("rollback-" + token[:24])
    if os.path.lexists(destination):
        raise Error("Existing rollback preparation evidence")
    def quiet():
        if check() is not True or vol.namespace_digest(podman) != reviewed["namespace_mapping_sha256"]:
            raise Error("Rollback quiescence or mapping changed")
    quiet()
    existing = set(podman("volume", "ls", "--format", "{{.Name}}").splitlines())
    if existing & set(names.values()):
        raise Error("Fresh rollback volume collision")
    evidence = reviewed["verified_disposable_restores"]
    body = dict(evidence)
    digest = body.pop("receipt_sha256", None)
    if (digest != cfg.core_build.canonical(body)
            or evidence["transaction_sha256"] != reviewed["preparation_sha256"]
            or set(evidence["restored"]) != set(vol.KEYS)):
        raise Error("Original restoration receipt mismatch")
    # Verify every archive against the retained, separately tested restore
    # volume before creating any new volume. No original data comparison.
    for key in vol.KEYS:
        quiet()
        archive = root / "archives" / (key + ".tar")
        receipt = reviewed["archive_receipts"][key]
        if rec.read_json(root / "archives" / (key + ".json")) != receipt:
            raise Error("Backup receipt changed")
        item = evidence["restored"][key]
        expected_name = "ai-contained-m3-restore-" + reviewed["preparation_sha256"][:24] + "-" + key
        if item != {"volume": expected_name, "inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Disposable restore identity mismatch")
        if podman("volume", "inspect", "--format",
                  '{{index .Labels "' + vol.LABEL + '"}}', expected_name) != reviewed["preparation_sha256"]:
            raise Error("Disposable restore label mismatch")
        path, _ = vol.path_for(podman, expected_name)
        if vol.worker(podman, "verify", path, archive, receipt) != {"inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Verified backup or disposable restore changed")
    quiet()
    destination.mkdir(mode=0o700)
    cfg.sync_dir(root)
    cfg.write_exclusive(destination / "intent.json", json.dumps(reviewed, sort_keys=True).encode())
    restored = {}
    for key in vol.KEYS:
        quiet()
        name = names[key]
        if name in podman("volume", "ls", "--format", "{{.Name}}").splitlines():
            raise Error("Rollback volume appeared after approval")
        if podman("volume", "create", "--label", LABEL + "=" + token, name) != name:
            raise Error("Fresh rollback volume creation failed")
        if podman("volume", "inspect", "--format", '{{index .Labels "' + LABEL + '"}}', name) != token:
            raise Error("Rollback volume label mismatch")
        path, probe = vol.path_for(podman, name)
        protected = [vol.path_for(podman, n)[0] for n in adoption.VOLUMES.values()]
        protected += [vol.path_for(podman, evidence["restored"][k]["volume"])[0] for k in vol.KEYS]
        if any(path == p or path in p.parents or p in path.parents for p in protected):
            raise Error("Fresh rollback volume overlaps protected data")
        receipt = reviewed["archive_receipts"][key]
        if probe["available_bytes"] < receipt["logical_bytes"] + bp.RESERVE:
            raise Error("Insufficient fresh rollback volume capacity")
        quiet()
        archive = root / "archives" / (key + ".tar")
        expected = {"inventory_sha256": receipt["inventory_sha256"]}
        if vol.worker(podman, "restore", path, archive, receipt) != expected:
            raise Error("Fresh rollback restoration failed")
        quiet()
        if vol.worker(podman, "verify", path, archive, receipt) != expected:
            raise Error("Fresh rollback restoration verification failed")
        restored[key] = {"volume": name, **expected}
        cfg.write_exclusive(destination / (key + ".json"), json.dumps(restored[key], sort_keys=True).encode())
    # Preserve the proposed mapping privately, never install legacy units here.
    for rel, item in reviewed["mapped_legacy_sources"].items():
        if rel not in cfg.OLD or not rel.endswith(".container"):
            raise Error("Unexpected rollback source path")
        data = item["content"].encode("utf-8")
        if cfg.preview.digest(data) != item["sha256"]:
            raise Error("Rollback mapping digest mismatch")
        cfg.write_exclusive(destination / Path(rel).name, data)
    quiet()
    result = {"schema": 1, "plan_sha256": reviewed["plan_sha256"],
              "restored": restored, "legacy_start_authorized": False,
              "originals_retained": True, "rehearsal_only": rehearsal}
    cfg.write_exclusive(destination / "complete.json", json.dumps(result, sort_keys=True).encode())
    return result


def no_target_consumers(podman, names, approved_ids, expected_named=None):
    """Inspect fresh/disposable roots too, not just the original seven.

    Preserve existing exact stopped external-container exceptions. Reject
    custom mount types, unknown bind sources and any named consumer.
    """
    from lifecycle import migration_quiescence as q
    store = Path(podman("info", "--format", "{{.Store.VolumePath}}"))
    if not store.is_absolute() or ".." in store.parts:
        raise Error("Unexpected rollback volume store")
    roots = [str(store / name) for name in sorted(names)]
    before = q.names(podman("ps", "--all", "--format", "{{.Names}}"))
    sources = []
    expected_named = {} if expected_named is None else expected_named
    if not set(expected_named) <= set(names):
        raise Error("Unexpected allowed named consumer mapping")
    for name in sorted(before):
        rows = json.loads(podman("container", "inspect", "--format", "{{json .Mounts}}", name))
        if rows is None:
            rows = []
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise Error("Malformed rollback consumer inventory")
        for row in rows:
            kind = row.get("Type")
            if kind == "volume" and row.get("Name") in names:
                if expected_named.get(row["Name"]) != name:
                    raise Error("Rollback volume has an unexpected named consumer")
            if kind == "bind":
                source = row.get("Source")
                if not isinstance(source, str) or not Path(source).is_absolute():
                    raise Error("Unexpected rollback bind source")
                sources.append((name, source))
            elif kind not in ("volume", "tmpfs"):
                raise Error("Unreviewed rollback mount type")
    items = roots + [source for _, source in sources]
    canonical = []
    for offset in range(0, len(items), 32):
        batch = items[offset:offset+32]
        resolved = json.loads(podman("unshare", "python3", "-B", "-c", q.RESOLVE, json.dumps(batch)))
        if (not isinstance(resolved, list) or len(resolved) != len(batch)
                or any(not isinstance(p, str) or not Path(p).is_absolute() for p in resolved)):
            raise Error("Malformed rollback canonical path inventory")
        canonical.extend(resolved)
    approved = set(approved_ids)
    observed = {}
    for (name, source), resolved in zip(sources, canonical[len(roots):]):
        if any(q.overlaps(source, original) or q.overlaps(resolved, actual)
               for original, actual in zip(roots, canonical[:len(roots)])):
            if name.startswith("ai-contained-") or name in q.KNOWN:
                raise Error("Project container overlaps rollback target")
            if name not in observed:
                observed[name] = q.stopped_state(podman, name)
            state = observed[name]
            if state["id"] not in approved or not q.safely_stopped(state):
                raise Error("External container overlaps rollback target")
    for name, state in observed.items():
        if q.stopped_state(podman, name) != state:
            raise Error("External rollback consumer changed")
    if q.names(podman("ps", "--all", "--format", "{{.Names}}")) != before:
        raise Error("Rollback consumer inventory changed")
    return True


class RehearsalCommands:
    """Only exact reviewed fresh volume creation and archive restore.

    All other commands pass through the read-only metadata adapter. Restore
    cannot target any other path, even if a caller supplies a different one.
    """
    def __init__(self, root, reviewed, query, run=migration_commands.invoke):
        self.root = Path(root)
        self.review = reviewed
        self.query = query
        self.run = run

    def __call__(self, *args):
        names = self.review["fresh_volumes"]
        token = self.review["rollback_identity"]
        if args[:2] == ("volume", "create"):
            if len(args) != 5 or args[2:4] != ("--label", LABEL + "=" + token) or args[4] not in names.values():
                raise Error("Unreviewed rollback volume creation")
            return self.run(("podman", "--remote=false", *args), self.root, 120)
        if args[:4] == ("unshare", "python3", "-B", "-c") and len(args) >= 5 and args[4] == vol.WORKER:
            if (len(args) != 10 or args[5] != str(vol.ROOT)
                    or args[6] not in ("verify", "restore")):
                raise Error("Unreviewed rollback archive operation")
            archive = Path(args[8])
            key = archive.stem
            if (key not in vol.KEYS or archive != self.root / "archives" / (key + ".tar")
                    or json.loads(args[9]) != self.review["archive_receipts"][key]):
                raise Error("Unreviewed rollback archive receipt or path")
            target = names[key]
            if args[6] == "restore":
                if self.query("volume", "inspect", "--format",
                              '{{index .Labels "' + LABEL + '"}}', target) != token:
                    raise Error("Restore target label mismatch")
                path, _ = vol.path_for(self.query, target)
                if Path(args[7]) != path:
                    raise Error("Restore target outside approved fresh volume")
                return self.run(("podman", "--remote=false", *args), self.root, 1800)
            allowed = [self.review["verified_disposable_restores"]["restored"][key]["volume"]]
            if target in self.query("volume", "ls", "--format", "{{.Name}}").splitlines():
                allowed.append(target)
            if not any(Path(args[7]) == vol.path_for(self.query, name)[0] for name in allowed):
                raise Error("Unreviewed verification target")
            return self.query(*args)
        # Use existing observation-only whitelist, explicitly exclude all
        # mutation families (including systemd and all other archive workers).
        if (args[:2] in (("container", "inspect"), ("volume", "inspect"),
                         ("volume", "ls"), ("network", "inspect"),
                         ("unshare", "cat"), ("unshare", "/usr/bin/du"))
                or args[:1] in (("ps",), ("info",))
                or (len(args) == 6 and args[:4] == ("unshare", "python3", "-B", "-c")
                    and args[4] in (vol.storage.PATH_PROBE, quiet.RESOLVE))):
            return self.query(*args)
        raise Error("Unreviewed rollback operation")


def rehearsal_proposal(config, root, query, podman, system_query, legacy_inventory):
    review = staged_activation.proposal(config, root, query, podman, system_query, legacy_inventory)
    # An expired GPU permission does not prevent volume restoration.
    # All other preflight blockers must be resolved first.
    if review["blockers"] not in ([], ["NVIDIA host prerequisites not satisfied"]):
        raise Error("Unexpected staged activation blockers")
    preparation = rec.read_plan(root)
    rollback = plan(root, preparation, review)
    names = set(rollback["fresh_volumes"].values())
    if names & set(podman("volume", "ls", "--format", "{{.Name}}").splitlines()):
        raise Error("Rollback rehearsal volume collision; do not replay")
    if os.path.lexists(root / ("rollback-" + rollback["rollback_identity"][:24])):
        raise Error("Rollback rehearsal evidence already exists; do not replay")
    protected = names | {item["volume"] for item in rollback["verified_disposable_restores"]["restored"].values()}
    no_target_consumers(podman, protected, preparation["approved_stopped_external_ids"])
    return review, rollback


def rehearse(config, root, reviewed, answer, query, podman, system_query, legacy_inventory,
             lock=cfg.core_build.lock_runtime):
    if (reviewed.get("rehearsal_only") is not True
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "REHEARSE-ROLLBACK " + reviewed["plan_sha256"]):
        raise Error("Rollback rehearsal not authorized")
    with lock():
        review, fresh = rehearsal_proposal(config, root, query, podman, system_query, legacy_inventory)
        if fresh != reviewed:
            raise Error("Rollback rehearsal plan changed after approval")
        preparation, staged, state = stage.read_stage(root)
        if state != review["journal"]:
            raise Error("Journal changed before rollback rehearsal")
        protected = set(fresh["fresh_volumes"].values()) | {
            item["volume"] for item in fresh["verified_disposable_restores"]["restored"].values()}
        def check():
            stage.stopped(config, root, preparation, staged, query, podman, legacy_inventory)
            if tx.Journal(root, preparation["plan_sha256"]).read() != state:
                raise Error("Journal changed during rehearsal")
            return no_target_consumers(podman, protected, preparation["approved_stopped_external_ids"])
        commands = RehearsalCommands(root, fresh, podman)
        result = restore_fresh(root, fresh, answer, commands, check, rehearsal=True)
        # Recheck all originals, archives, independently restored evidence,
        # exact effective configuration and image identities after writes.
        if staged_activation.proposal(config, root, query, podman, system_query, legacy_inventory) != review:
            raise Error("Original staged activation evidence changed during rehearsal")
        check()
        return result
