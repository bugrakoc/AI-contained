# SPDX-License-Identifier: GPL-3.0-only
"""Portable data selection and reversible removal using one installation manifest."""
import os
from pathlib import Path
import re

from lifecycle import portable_install as p, manual_restore as restore
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import migration_mapping as mapping, migration_archive as archive
from lifecycle import migration_volume_backup as vol, migration_publication as pub
from lifecycle import migration_stage as stage, migration_switchback as switchback
from lifecycle import migration_transaction as tx, migration_diagnostics as diagnostic
from lifecycle import migration_commands as commands, migration_rollback as rollback
from lifecycle import core_build, package_operations as ops

Error = cfg.Error
BACKUP = re.compile(r"portable-backup-[a-z0-9_]{8}")
PREFIX = "ai-contained-m3-restore-"


def validate_mapping(root, value):
    volumes = mapping.checked(value["volumes"], portable=True)
    if volumes == p.VOLUMES:
        return None
    token = volumes["workspace"][len(PREFIX):-len("-workspace")]
    if not mapping.TOKEN.fullmatch(token):
        raise Error("Unknown portable restore mapping")
    targets = {key: PREFIX+token+"-"+key for key in vol.KEYS}
    if any(volumes[k]!=n for k,n in targets.items()):
        raise Error("Mixed portable restore mappings")
    record=reg.read(root/("portable-restore-"+token+".json"))
    if (not isinstance(record,dict) or set(record)!={"schema","backup","backup_sha256",
            "installation","namespace","restored_volumes","active_mapping_changed"}
            or record["schema"]!=1 or record["installation"]!=value["identity"]
            or record["namespace"]!=value["namespace"] or record["restored_volumes"]!=targets
            or record["active_mapping_changed"] is not False
            or not reg.valid_digest(record["backup_sha256"])
            or not isinstance(record["backup"],str) or not BACKUP.fullmatch(record["backup"])):
        raise Error("Invalid portable restore receipt")
    return record


def selection(root, config, value, token, podman):
    if token=="original":
        volumes=dict(p.VOLUMES)
    else:
        if not isinstance(token,str) or not mapping.TOKEN.fullmatch(token):
            raise Error("Select exact restore token or original")
        volumes=dict(p.VOLUMES,**{k:PREFIX+token+"-"+k for k in vol.KEYS})
    if volumes==value["volumes"]:
        raise Error("Data mapping already selected")
    desired=dict(value,volumes=volumes,
                 files=p.render(config,value["images"],value["mode"],volumes))
    validate_mapping(root,desired)
    p.check_resources(podman,desired)
    return desired


def read_backup(root, name, value):
    if not isinstance(name,str) or not BACKUP.fullmatch(name):
        raise Error("Select a portable-backup directory by name")
    directory=cfg.safe_dir(root/name,private=True)
    saved=reg.read(directory/"backup.json")
    if (not isinstance(saved,dict) or set(saved)!={"schema","installation","archives","models_and_secrets_archived"}
            or saved["schema"]!=1 or saved["models_and_secrets_archived"] is not False
            or saved["installation"]["identity"]!=value["identity"]
            or saved["installation"]["namespace"]!=value["namespace"]
            or set(saved["archives"])!=set(vol.KEYS)):
        raise Error("Backup does not belong to this local installation")
    volumes=mapping.checked(saved["installation"]["volumes"],portable=True)
    archives=cfg.safe_dir(directory/"archives",private=True)
    for key in vol.KEYS:
        receipt=saved["archives"][key]
        if reg.read(archives/(key+".json"))!=receipt:
            raise Error("Backup archive receipt mismatch")
        with archive.verified_stream(archives/(key+".tar")) as stream:
            archive.verify(stream,receipt)
    # Reuse the same fresh-volume extraction worker as the migrated path.
    return {"schema":1,"installation":value["identity"],"namespace":value["namespace"],
            "volumes":volumes,"archives":saved["archives"],"backup_sha256":core_build.canonical(saved)}


def run_restore(root,config,name,podman,host_check,ask,show,*,apply=False,interactive=False,
                lock=diagnostic.lock_runtime):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        value=p.read_installation(root,config,podman)
        manifest=read_backup(root,name,value)
        return ops.seal({"schema":1,"operation":"restore","backup":name,
                         "backup_sha256":manifest["backup_sha256"],"archives":manifest["archives"],
                         "target":"fresh named volumes","active_mapping_changed":False,
                         "persistent_data_deletion":False}),manifest
    with lock():
        reviewed,manifest=current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed,"RESTORE",ask,show,interactive=interactive)
    with lock():
        if current()!=(reviewed,manifest):
            raise Error("Backup changed after approval")
        result=restore.restore(root,name,manifest,podman,portable=True)
        token=result["restored_volumes"]["workspace"].split("-")[-2]
        show(dict(result,operation="restore",outcome="passed",restore_token=token,
                  select_command="./ai-contained select-restore "+token+" --apply"))
    return 0


def allowed_mixture(actual, target):
    if set(actual)!=p.PATHS or set(target)!=p.PATHS:
        raise Error("Unexpected portable source inventory")
    for rel in p.PATHS:
        if actual[rel]!=target[rel] and not (rel in cfg.NEW and actual[rel] is None):
            raise Error("Unknown portable source bytes: "+rel)


def detached_state(config,value):
    actual=p.sources(config)
    allowed_mixture(actual,value["files"])
    missing=[rel for rel in cfg.NEW if actual[rel] is None]
    return "detached" if len(missing)==len(cfg.NEW) else "partial" if missing else "installed"


def change_sources(config,value,stopped,*,install):
    target=value["files"]
    paths=sorted(cfg.NEW,key=lambda rel: (not rel.endswith(".sh"),rel.endswith(".target"),rel)
                 if install else (not rel.endswith(".target"),rel))
    for rel in paths:
        if p.permit_state(config) or stopped() is not True:
            raise Error("Configuration changes require a fenced stopped deployment")
        actual=p.sources(config)
        allowed_mixture(actual,target)
        path=config/rel
        raw,mode=pub.unpack(target[rel])
        if install and actual[rel] is None:
            stage.atomic_install(p.mkdir_sources(config,rel),raw,mode)
        elif not install and actual[rel] is not None:
            if cfg.read_file(path)!=(raw,mode):
                raise Error("Source changed before removal")
            path.unlink()
            cfg.sync_dir(path.parent)
    if detached_state(config,value)!=("installed" if install else "detached"):
        raise Error("Configuration change incomplete")


def run_detach(root,config,operation,query,podman,host_check,ask,show,*,
               apply=False,interactive=False,lock=diagnostic.lock_runtime,run=commands.invoke):
    if operation not in ("uninstall","reinstall"):
        raise Error("Unknown detach operation")
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        value=p.read_installation(root,config,podman,allow_detached=True)
        state=detached_state(config,value)
        runtime=p.snapshot(podman,query,value)
        if operation=="uninstall":
            if state!="installed":
                raise Error("Use reinstall for an incomplete detachment")
            p.verify_loaded(config,value,query)
        elif state=="installed" or runtime!="stopped" or p.permit_state(config):
            raise Error("Reinstall requires a detached, fenced and stopped deployment")
        return ops.seal({"schema":1,"operation":operation,"configuration_state":state,
                         "deployment_state":runtime,"configuration_sha256":core_build.canonical(value),
                         "volumes":value["volumes"],"persistent_data_deletion":False,
                         "network_downloads":False,"starts_deployment":False}),value
    with lock():
        reviewed,value=current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed,operation.upper(),ask,show,interactive=interactive)
    with lock():
        if current()!=(reviewed,value):
            raise Error("Detach plan changed")
        p.fence(config)
        if reviewed["deployment_state"]!="stopped":
            run(("systemctl","--user","stop",*tx.NEW),root,600)
        def stopped():
            return p.stopped(podman,query,value)
        stopped()
        change_sources(config,value,stopped,install=operation=="reinstall")
        run(("systemctl","--user","daemon-reload"),root,60)
        stopped()
        if operation=="reinstall":
            p.verify_loaded(config,value,query)
        show({"operation":operation,"outcome":"passed","deployment_state":"stopped",
              "configuration_detached":operation=="uninstall","persistent_data_preserved":True,
              "retained_network_and_manifest":True})
    return 0


def switch_data_sources(config,before,after,stopped):
    """Known exact source bytes only; the startup permit remains absent."""
    allowed={p.path_for_unit(name+".service") for name in p.NAMES.values()}
    for rel in sorted(p.PATHS):
        current=p.sources(config)
        if any(current[k] not in (before["files"][k],after["files"][k]) for k in p.PATHS):
            raise Error("Unexpected source during data selection")
        if current[rel]==after["files"][rel]:
            continue
        if rel not in allowed or p.permit_state(config) or stopped() is not True:
            raise Error("Unreviewed or unfenced data selection")
        raw,mode=pub.unpack(current[rel])
        data,new_mode=pub.unpack(after["files"][rel])
        if mode!=new_mode:
            raise Error("Unexpected data selection mode")
        switchback.replace_exact(config/rel,raw,mode,data)
    if p.sources(config)!=after["files"]:
        raise Error("Data mapping publication incomplete")
