# SPDX-License-Identifier: GPL-3.0-only
"""Transaction-bound configuration publication for supported M2 -> M3 layout.

Recovery can reconcile a mixture of known exact before/after files, without
replaying unknown writes. Does not load units or grant startup authorization.
Caller must hold lock, record intent and prove quiescence before each change.
"""
import os
from pathlib import Path
from lifecycle import migration_config as cfg, migration_mapping as mapping
from lifecycle import migration_registry as registry, migration_stage as stage
from lifecycle import migration_switchback as old_switchback
from lifecycle import migration_activation_preview as activation
from lifecycle import adoption_preview as adoption

Error=cfg.Error
PATHS=cfg.OLD|cfg.NEW
MANIFEST="configuration-manifest.json"


def record(data,mode):
    return {"content":data.decode("utf-8"),"mode":format(mode,"04o"),
            "sha256":cfg.preview.digest(data)}


def unpack(item):
    if item is None:
        return None
    if (not isinstance(item,dict) or set(item)!={"content","mode","sha256"}
            or not isinstance(item["content"],str)
            or not isinstance(item["mode"],str)
            or not __import__("re").fullmatch(r"0[0-7]{3}",item["mode"])):
        raise Error("Invalid configuration record")
    data=item["content"].encode()
    mode=int(item["mode"],8)
    if not data or len(data)>cfg.LIMIT or mode & 0o022 or cfg.preview.digest(data)!=item["sha256"]:
        raise Error("Configuration digest or mode mismatch")
    return data,mode


def inspect(config):
    cfg.safe_dir(config)
    helper=config/"ai-contained/m3"
    if os.path.lexists(helper):
        cfg.safe_dir(helper,private=True)
        if {p.name for p in helper.iterdir()}-{"ipc-lifecycle.sh"}:
            raise Error("Unexpected M3 helper directory inventory")
    if os.path.lexists(config/"containers/systemd/ai-contained.network"):
        raise Error("Conflicting replacement network source")
    result={}
    for rel in sorted(PATHS):
        path=config/rel
        result[rel]=record(*cfg.read_file(path)) if os.path.lexists(path) else None
    return result


def components(files,role):
    names=adoption.NAMES if role=="legacy" else {k:"ai-contained-"+k for k in adoption.NAMES}
    result={}
    for name in names.values():
        rel="containers/systemd/"+name+".container"
        result[rel]=files[rel]["content"]
    return result


def desired_files(config,volumes,images,mode):
    files=adoption.mapped_files({k:{"id":v} for k,v in images.items()},mode,config)
    current=components(files,"new")
    changed=mapping.remap(current,"new",adoption.VOLUMES,volumes)
    for rel,content in changed.items():
        files[rel]=record(content.encode(),int(files[rel]["mode"],8))
    rel=activation.EXEC
    amended=activation.amendment(files[rel]["content"].encode())
    files[rel]=record(amended,0o600)
    stage.check_native(stage.validate_files(files))
    return files


def proposal(config,volumes,images,mode):
    before=inspect(config)
    if any(before[rel] is None for rel in cfg.OLD):
        raise Error("Incomplete prior legacy configuration")
    present={rel for rel in cfg.NEW if before[rel] is not None}
    if present not in (set(),set(cfg.NEW)):
        raise Error("Partial pre-existing M3 configuration")
    if mapping.source_mapping(components(before,"legacy"),"legacy")!=mapping.checked(volumes):
        raise Error("Prior configuration volume mapping differs")
    after=dict(before,**desired_files(config,volumes,images,mode))
    return registry.seal({"schema":1,"operation":"review-exact-configuration",
                          "before":before,"after":after})


def validate_manifest(manifest,plan):
    if (not isinstance(manifest,dict) or set(manifest)!={"schema","operation","before","after","plan_sha256"}
            or manifest["schema"]!=1 or manifest["operation"]!="review-exact-configuration"
            or registry.tx.digest_record(manifest)!=manifest["plan_sha256"]
            or manifest["plan_sha256"]!=plan["source_hashes"].get("configuration")):
        raise Error("Configuration manifest not bound to approved plan")
    before,after=manifest["before"],manifest["after"]
    if set(before)!=PATHS or set(after)!=PATHS:
        raise Error("Unexpected configuration inventory")
    for rel in PATHS:
        unpack(before[rel])
        unpack(after[rel])
        if rel in cfg.OLD and (before[rel] is None or after[rel]!=before[rel]):
            raise Error("Prior source changed in staging plan")
    if mapping.source_mapping(components(before,"legacy"),"legacy")!=plan["source_volumes"]:
        raise Error("Captured legacy mapping differs")
    if mapping.source_mapping(components(after,"new"),"new")!=plan["source_volumes"]:
        raise Error("Staged mapping differs")
    stage.validate_files({rel:after[rel] for rel in cfg.NEW})
    return manifest


def capture(config,root,manifest,plan):
    validate_manifest(manifest,plan)
    if inspect(config)!=manifest["before"]:
        raise Error("Configuration changed after approval")
    registry.write(root/MANIFEST,manifest)
    if registry.read(root/MANIFEST)!=manifest or inspect(config)!=manifest["before"]:
        raise Error("Configuration changed during capture")
    return True


def rollback_files(manifest,plan,forward):
    validate_manifest(manifest,plan)
    before=manifest["before"]
    target=registry.rollback_mapping(plan,forward)
    if target==plan["source_volumes"]:
        return dict(before)
    changed=mapping.remap(components(before,"legacy"),"legacy",plan["source_volumes"],target)
    result=dict(before)
    for rel,content in changed.items():
        result[rel]=record(content.encode(),int(before[rel]["mode"],8))
    return result


def classification(config,allowed,target):
    """Known mixture is recoverable; never accept a foreign byte or mode."""
    current=inspect(config)
    if set(target)!=PATHS or any(set(state)!=PATHS for state in allowed):
        raise Error("Unexpected publication path inventory")
    if any(current[rel] not in [state[rel] for state in allowed] for rel in PATHS):
        raise Error("Unknown configuration bytes or permissions; refuse publication")
    return "after" if current==target else "before"


def publish(config,root,plan,check,*,forward=None):
    """Forward or rollback publication from transaction-bound known states.

    Caller provides forward journal only for rollback. Capture must already
    be durable. Reconcile exact known per-file mixtures, not arbitrary edits.
    """
    manifest=validate_manifest(registry.read(root/MANIFEST),plan)
    before,after=manifest["before"],manifest["after"]
    if forward is None:
        target=after
        allowed=(before,after)
        # Forward operation never resumes an interrupted write. Only
        # rollback may reconcile known mixtures after failure.
        if inspect(config)!=before:
            raise Error("Forward publication requires unchanged prior state")
    else:
        registry.tx.validate_state(forward,plan["plan_sha256"])
        target=rollback_files(manifest,plan,forward)
        allowed=(before,after,target)
    if check() is not True:
        raise Error("Publication requires fenced quiescence")
    classification(config,allowed,target)
    # Helpers first, targets last; both roles must remain fenced throughout.
    for rel in sorted(PATHS,key=lambda p:(0 if p.endswith(".sh") else 2 if p.endswith(".target") else 1,p)):
        if check() is not True:
            raise Error("Quiescence lost during publication")
        current=inspect(config)
        if any(current[p] not in [state[p] for state in allowed] for p in PATHS):
            raise Error("Unknown configuration appeared during publication")
        if current[rel]==target[rel]:
            continue
        path=config/rel
        desired=unpack(target[rel])
        observed=unpack(current[rel])
        if observed is None:
            if path.parent==config/"ai-contained/m3" and not os.path.lexists(path.parent):
                cfg.safe_dir(path.parent.parent)
                path.parent.mkdir(mode=0o700)
                cfg.sync_dir(path.parent.parent)
            stage.atomic_install(path,*desired)
        elif desired is None:
            if cfg.read_file(path)!=observed:
                raise Error("Configuration changed before removal")
            path.unlink()
            cfg.sync_dir(path.parent)
        else:
            if desired[1]!=observed[1]:
                raise Error("Replacement cannot change captured permissions")
            old_switchback.replace_exact(path,observed[0],observed[1],desired[0])
    if check() is not True or inspect(config)!=target:
        raise Error("Configuration publication postcondition not verified")
    return True
