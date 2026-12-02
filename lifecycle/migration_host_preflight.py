# SPDX-License-Identifier: GPL-3.0-only
"""Read-only integrated preflight for the reviewed local M2/M3 lineage.

This is deliberately not portable artifact approval. The first supported
baseline is the completed controlled rollback; subsequent attempts must
derive their baseline from that lineage and a completed registry rollback.
No registry, archive, unit or volume is created by this module.
"""
import json
import os
from pathlib import Path
import shlex
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import migration_host_coordinator as coord, migration_publication as pub
from lifecycle import migration_guard as guard, migration_transaction as tx
from lifecycle import migration_mapping as mapping, migration_host_storage as storage
from lifecycle import migration_host_policy as policy, migration_quiescence as quiet
from lifecycle import migration_volume_backup as vol, migration_reserve as reserve
from lifecycle import migration_recovery as old_recovery, migration_switchback as old_switchback
from lifecycle import migration_rollback as old_rollback, migration_runtime as runtime
from lifecycle import backup_preview, install_checks, build_evidence, adoption_checks

Error=cfg.Error
canonical=cfg.core_build.canonical


def read_historical(root):
    """Read completed evidence, never compare the now-live reserve contents
    with their pre-migration archive. The reserve is current M2 data.
    """
    preparation=old_recovery.read_plan(root)
    staged=old_switchback.staged_record(root,preparation)
    state=tx.Journal(root,preparation["plan_sha256"]).read()
    activation=reg.read(root/"activation-intent.json")
    activated=reg.read(root/"activation-complete.json")
    rollback=reg.read(root/old_switchback.INTENT)
    complete=reg.read(root/old_switchback.COMPLETE)
    if (state["completed"]!=list(tx.STEPS) or state["pending"] is not None
            or tx.digest_record(activation)!=activation.get("plan_sha256")
            or activation.get("preparation_sha256")!=preparation["plan_sha256"]
            or activation.get("blockers")!=[] or activation.get("implementation_blockers")!=[]
            or activated.get("activation_sha256")!=activation["plan_sha256"]
            or activated.get("journal")!=state
            or activated.get("runtime",{}).get("passed") is not True
            or tx.digest_record(rollback)!=rollback.get("plan_sha256")
            or rollback.get("operation")!="rollback-to-verified-reserve"
            or rollback.get("activation_sha256")!=activation["plan_sha256"]
            or rollback.get("preparation_sha256")!=preparation["plan_sha256"]
            or rollback.get("stage_sha256")!=staged["plan_sha256"]
            or rollback.get("journal")!=state
            or rollback.get("blockers")!=[]
            or complete.get("rollback_sha256")!=rollback["plan_sha256"]
            or complete.get("reserve_now_legacy_data") is not True
            or complete.get("original_volumes_retained") is not True
            or complete.get("migration_retry_requires_new_transaction") is not True
            or complete.get("runtime",{}).get("passed") is not True
            or complete["runtime"].get("role")!="legacy"
            or complete["runtime"].get("images")!=preparation["legacy_images"]):
        raise Error("Completed controlled rollback lineage not established")
    intent,_=reserve.read_reserve(root,preparation)
    if (rollback.get("reserve_sha256")!=intent["plan_sha256"]
            or rollback.get("volumes")!=intent["fresh_volumes"]
            or rollback.get("legacy_images")!=preparation["legacy_images"]
            or rollback.get("mapped_source_hashes")!={k:v["sha256"] for k,v in intent["mapped_legacy_sources"].items()}):
        raise Error("Historical rollback mapping differs from reviewed reserve")
    captured=reg.read(root/"configuration/receipt.json")
    cfg.verify(root/"configuration",captured)
    if (captured["legacy"]!=preparation["configuration"]["legacy"]
            or captured["staged"]!=preparation["configuration"]["staged"]):
        raise Error("Historical configuration capture differs")
    files={}
    for rel,item in captured["legacy"].items():
        raw,_=cfg.read_file(root/"configuration/legacy"/rel,private=True)
        files[rel]=pub.record(raw,int(item["mode"],8))
    for rel,item in intent["mapped_legacy_sources"].items():
        files[rel]={k:item[k] for k in ("content","mode","sha256")}
    files.update(staged["configuration"])
    if set(files)!=pub.PATHS:
        raise Error("Incomplete historical source inventory")
    volumes=mapping.checked(dict(mapping.adoption.VOLUMES,**intent["fresh_volumes"]))
    return {"files":files,"volumes":volumes,"mode":staged["mode"],
            "namespace":preparation["namespace_mapping_sha256"],
            "legacy_images":preparation["legacy_images"],
            "approved_ids":preparation["approved_stopped_external_ids"],
            "labels":{name:(old_rollback.LABEL,intent["rollback_identity"])
                      for name in intent["fresh_volumes"].values()},
            "lineage_sha256":rollback["plan_sha256"]}


def baseline(registry,historical):
    history=read_historical(historical)
    prior=registry.inspect() if os.path.lexists(registry.root) else None
    if prior is None:
        return history,None
    term=prior["terminal"]
    if term is None or term["outcome"]!="rolled-back":
        raise Error("Current migration must be rolled back before retry")
    context=coord.validate_context(prior["plan"],reg.read(registry.directory(prior["reference"])/coord.CONTEXT))
    if (context["legacy_images"]!=history["legacy_images"] or context["mode"]!=history["mode"]
            or context["namespace"]!=history["namespace"]):
        raise Error("Retry lineage differs from historical installation")
    files=pub.rollback_files(context["manifest"],prior["plan"],prior["journal"])
    volumes=term["live_volumes"]
    labels=dict(history["labels"])
    # Reconstruct provenance of all retained attempt-specific data; current
    # live names must belong to an actual recorded restoration.
    ref=prior["reference"]
    while ref is not None:
        value,_=registry.load(ref)
        for name in storage.reserve_names(value).values():
            labels[name]=(vol.LABEL,value["plan_sha256"])
        ref=value["predecessor"]
    for key in mapping.WRITABLE:
        name=volumes[key]
        if name not in labels:
            raise Error("Retry volume lacks recorded lineage")
    return dict(history,files=files,volumes=volumes,labels=labels,
                lineage_sha256=term["plan_sha256"]),prior["reference"]


def live_assert(config,unit,role,bus=policy.stage.bus_query,*,permitted="legacy"):
    service="org.freedesktop.systemd1"
    obj=shlex.split(bus("call",service,"/org/freedesktop/systemd1",
                       service+".Manager","LoadUnit","s",unit))
    if len(obj)!=2 or obj[0]!="o" or not __import__("re").fullmatch(r"/org/freedesktop/systemd1/unit/[A-Za-z0-9_]+",obj[1]):
        raise Error("Unexpected loaded assertion object")
    fields=shlex.split(bus("get-property",service,obj[1],service+".Unit","Asserts"))
    path=guard.selector_path(config)/"active"/(role+".permit")
    if len(fields)!=7 or fields[:6]!=["a(sbbsi)","1","AssertPathExists","false","false",str(path)] or fields[6] not in ("-1","0","1"):
        raise Error("Live startup assertion differs from reviewed policy: "+unit)
    if os.path.lexists(path)!=(role==permitted):
        raise Error("Live startup permit differs from expected role")
    return True


def live_policy(config,expected,query,*,runtime_dir=None,assert_check=live_assert,
                generate=old_switchback.generated_legacy,attempts=48):
    """Compare actual loaded native/generated units before any mutation."""
    if guard.verify(config)!="legacy" or pub.inspect(config)!=expected:
        raise Error("Live source configuration differs from reviewed baseline")
    rd=Path(os.environ["XDG_RUNTIME_DIR"]) if runtime_dir is None else Path(runtime_dir)
    if not rd.is_absolute():
        raise Error("Invalid runtime path")
    present={u for u in policy.UNITS if expected[policy.source_path(u)] is not None}
    fragments={}
    for unit in policy.UNITS:
        load=query("show",unit,"-p","LoadState","--value")
        active=query("show",unit,"-p","ActiveState","--value")
        if unit not in present:
            if (load,active)!=("not-found","inactive"):
                raise Error("Unexpected absent unit: "+unit)
            continue
        wanted="active" if unit in quiet.ACTIVE_LEGACY or unit==tx.KEEP else "inactive"
        if (load,active)!=("loaded",wanted):
            raise Error("Unexpected live unit state: "+unit)
        if query("show",unit,"-p","NeedDaemonReload","--value")!="no":
            raise Error("User manager requires reload")
        fragment=Path(query("show",unit,"-p","FragmentPath","--value"))
        source=query("show",unit,"-p","SourcePath","--value") or str(fragment)
        rel=policy.source_path(unit)
        if source!=str(config/rel):
            raise Error("Loaded unit source differs: "+unit)
        if query("show",unit,"-p","UnitFileState","--value") not in ("static","generated"):
            raise Error("Unexpected unit enablement: "+unit)
        dropins=query("show",unit,"-p","DropInPaths","--value").split()
        if unit!=tx.KEEP:
            own=str(guard.guard_path(config,unit))
            if dropins.count(own)!=1:
                raise Error("Expected loaded guard absent or duplicated")
            dropins.remove(own)
            if assert_check(config,unit,"legacy" if unit in tx.OLD else "new") is not True:
                raise Error("Live startup assertion not verified")
        if any(not row["reviewed_policy_matches"] for row in adoption_checks.dropin_summary(" ".join(dropins))):
            raise Error("Unexpected live drop-in")
        data,_=cfg.read_file(fragment)
        if unit in policy.GENERATED:
            if fragment not in {rd/"systemd"/d/unit for d in ("generator","generator.early","generator.late")}:
                raise Error("Unexpected generated fragment location")
            fragments[unit]=policy.stage.normalized(data.decode("utf-8"))
        elif fragment!=config/rel or data!=pub.unpack(expected[rel])[0]:
            raise Error("Native unit differs from baseline")
        policy.dependency_policy(unit,query,present)
    if not old_switchback.match_generated(config,fragments,generate=generate,attempts=attempts):
        raise Error("Loaded fragments differ from independent generation")
    if pub.inspect(config)!=expected or guard.verify(config)!="legacy":
        raise Error("Live configuration changed during observation")
    return True


def live_storage(podman,history,plan,approved_ids):
    volumes=history["volumes"]
    mapping.verify_live(podman,volumes,"legacy")
    expected={volumes[key]:mapping.adoption.NAMES[c] for c,mounts in mapping.adoption.MOUNTS.items() for key in mounts}
    old_rollback.no_target_consumers(podman,storage.protected_names(podman,plan),approved_ids,expected_named=expected)
    store=podman("info","--format","{{.Store.VolumePath}}")
    uid=vol.storage.mapping(podman("unshare","cat","/proc/self/uid_map"))
    gid=vol.storage.mapping(podman("unshare","cat","/proc/self/gid_map"))
    paths={}
    for key,name in volumes.items():
        info=json.loads(podman("volume","inspect","--format",vol.VOLUME_FMT,name))
        path=vol.storage.volume_path(store,name,info)
        probe=json.loads(podman("unshare","python3","-B","-c",vol.storage.PATH_PROBE,str(path)))
        if (probe["namespace_root"] is not True or probe["nested_mount"] is not False
                or not vol.storage.contains(uid,probe["uid"]) or not vol.storage.contains(gid,probe["gid"])):
            raise Error("Live volume namespace or storage path unsafe")
        if key in mapping.WRITABLE:
            label,token=history["labels"][name]
            if podman("volume","inspect","--format",'{{index .Labels "'+label+'"}}',name)!=token:
                raise Error("Live recovery volume ownership label differs")
            paths[key]=(path,probe)
    for component,name in mapping.adoption.NAMES.items():
        for kind,expected_map in (("uid",uid),("gid",gid)):
            if vol.storage.mapping(podman("exec",name,"cat","/proc/self/"+kind+"_map"))!=expected_map:
                raise Error("Live container namespace differs")
    if canonical({"uid":uid,"gid":gid})!=history["namespace"]:
        raise Error("Historical namespace differs")
    return paths


def capacity(parent,podman,paths):
    # Volatile estimates must fit each time but are deliberately excluded
    # from the approval digest. Recheck exact stopped sizes in backup adapter.
    parent=cfg.safe_dir(parent,private=True)
    fs=os.statvfs(parent)
    dev=parent.stat().st_dev
    available={dev:fs.f_bavail*fs.f_frsize}
    required={dev:0}
    for path,probe in paths.values():
        amount=vol.measure(podman,path)
        required[dev]+=amount
        d=probe["device"]
        required[d]=required.get(d,0)+amount
        available[d]=min(available.get(d,probe["available_bytes"]),probe["available_bytes"])
    if any(available[d]<size+backup_preview.RESERVE for d,size in required.items()):
        raise Error("Insufficient estimated backup and reserve capacity")
    return {"estimated_bytes":sum(required.values()),"filesystems":len(required),
            "capacity_estimate_fits":True,"stopped_capacity_recheck_required":True}


def verify_live_network(podman):
    network="ai-contained-m1-net"
    sub=json.loads(podman("network","inspect","--format","{{json .Subnets}}",network))
    if (not isinstance(sub,list) or len(sub)!=1 or sub[0].get("subnet")!="10.203.71.0/29"
            or sub[0].get("gateway")!="10.203.71.1"
            or podman("network","inspect","--format","{{.Internal}}",network)!="true"
            or podman("network","inspect","--format","{{.DNSEnabled}}",network)!="false"
            or podman("network","inspect","--format","{{.IPv6Enabled}}",network)!="false"):
        raise Error("Retained network policy differs")
    if quiet.names(podman("ps","--all","--filter","network="+network,"--format","{{.Names}}"))!={
            mapping.adoption.NAMES["inference"],mapping.adoption.NAMES["webui"]}:
        raise Error("Unexpected retained network consumer")


def proposal(config,registry,historical,identity,query,podman,system_query,*,artifact=build_evidence.check,
             policy_check=live_policy):
    history,predecessor=baseline(registry,historical)
    mode=history["mode"]
    if (system_query("getenforce")!="Enforcing" or podman("info","--format","{{.Host.Security.Rootless}}")!="true"
            or install_checks.hardware(system_query,mode)[1]):
        raise Error("Rootless, SELinux or hardware prerequisites not satisfied")
    if pub.inspect(config)!=history["files"] or guard.verify(config)!="legacy":
        raise Error("Configuration or guard role differs from reviewed baseline")
    evidence=artifact(podman)
    if evidence.get("local_reviewed_build_evidence_matches") is not True:
        raise Error("Reviewed local candidate provenance unavailable")
    images={k:v["image_id"] for k,v in evidence["components"].items()}
    if images!={k:v[0] for k,v in mapping.adoption.REVIEWED.items()}:
        raise Error("Candidate image lineage differs")
    manifest=pub.proposal(config,history["volumes"],images,mode)
    context={"schema":1,"manifest":manifest,"legacy_images":history["legacy_images"],
             "mode":mode,"namespace":history["namespace"],"approved_ids":history["approved_ids"],
             "guard_baseline":{"kind":"existing"},"artifact_evidence":canonical(evidence),
             "secret_names":sorted(mapping.adoption.SECRETS.values())}
    plan=coord.make_plan(identity,predecessor,history["volumes"],images,context)
    if not set(context["secret_names"])<=quiet.names(podman("secret","ls","--format","{{.Name}}")):
        raise Error("Required secret names unavailable")
    if set(storage.reserve_names(plan).values()) & quiet.names(podman("volume","ls","--format","{{.Name}}")):
        raise Error("New reserve names already exist")
    states,jobs,known,consumers,binds,network=quiet.observe(query,podman,allow_stopped=context["approved_ids"])
    if (jobs or known!=quiet.OLD_CONTAINERS or not network or binds["blocking_bind_mounts"]
            or binds["unmatched_stopped_approval_count"] or binds["unreviewed_mount_types"]):
        raise Error("Live deployment has unexpected jobs or consumers")
    for component,name in mapping.adoption.NAMES.items():
        if (podman("container","inspect","--format","{{.State.Status}} {{.State.Health.Status}}",name)!="running healthy"
                or cfg.preview.normalize_id(podman("container","inspect","--format","{{.Image}}",name))!=history["legacy_images"][component]
                or cfg.preview.normalize_id(podman("image","inspect","--format","{{.Id}}",history["legacy_images"][component]))!=history["legacy_images"][component]):
            raise Error("Legacy image or health differs")
        rows=json.loads(podman("container","inspect","--format","{{json .Mounts}}",name))
        ipc=Path(os.environ["XDG_RUNTIME_DIR"])/"ai-contained-m2-ipc"
        if not runtime.mount_policy(component,rows,history["volumes"],ipc):
            raise Error("Legacy runtime mount policy differs")
        if not runtime.port_policy(component,json.loads(podman("container","inspect","--format","{{json .HostConfig.PortBindings}}",name))):
            raise Error("Legacy published port policy differs")
    verify_live_network(podman)
    paths=live_storage(podman,history,plan,context["approved_ids"])
    space=capacity(registry.root.parent,podman,paths)
    if policy_check(config,history["files"],query) is not True:
        raise Error("Live effective policy not verified")
    wanted=policy.GENERATED
    files={rel:item for rel,item in manifest["after"].items() if item is not None}
    if install_checks.generator_check(files,expected=wanted)["passed"] is not True:
        raise Error("Proposed Quadlet generation incomplete")
    if pub.inspect(config)!=manifest["before"] or guard.verify(config)!="legacy":
        raise Error("Configuration changed during preflight")
    report={"schema":1,"operation":"migrate","read_only":True,"apply_allowed":False,
            "scope":"reviewed local controlled rollback lineage; not portable installation",
            "plan_sha256":plan["plan_sha256"],"transaction_id":identity,
            "predecessor":predecessor,"historical_lineage_sha256":history["lineage_sha256"],
            "source_volumes":history["volumes"],"new_recovery_volumes":storage.reserve_names(plan),
            "legacy_images":history["legacy_images"],"candidate_images":images,
            "mode":mode,"approved_stopped_external_ids":context["approved_ids"],
            "capacity":space,"local_artifact_evidence_verified":True,
            "portable_release_provenance":False,"blockers":[],
            "remaining_gate":"Experimental controlled apply; live end-to-end validation outstanding"}
    return plan,context,report


def rollback_observation(config,registry,review,query,podman,system_query):
    """Read-only rollback eligibility; repeated under lock after approval.

    A stopped, fenced partial publication can be reconciled only when every
    source is an exact known before/after/recovery record. Never assume a
    running prior role still uses pristine backup data.
    """
    ref=review["transaction"]
    plan,forward=registry.load(ref)
    root=registry.directory(ref)
    context=coord.validate_context(plan,reg.read(root/coord.CONTEXT))
    if forward!=review["forward"]:
        raise Error("Rollback forward journal changed")
    if (system_query("getenforce")!="Enforcing"
            or podman("info","--format","{{.Host.Security.Rootless}}")!="true"
            or vol.namespace_digest(podman)!=context["namespace"]
            or install_checks.hardware(system_query,context["mode"])[1]):
        raise Error("Rollback host prerequisites not satisfied")
    if not set(context["secret_names"])<=quiet.names(podman("secret","ls","--format","{{.Name}}")):
        raise Error("Rollback requires retained secret identities")
    for image in context["legacy_images"].values():
        if cfg.preview.normalize_id(podman("image","inspect","--format","{{.Id}}",image))!=image:
            raise Error("Rollback requires retained immutable legacy images")
    manifest=context["manifest"]
    target=pub.rollback_files(manifest,plan,forward)
    current=pub.inspect(config)
    pub.classification(config,(manifest["before"],manifest["after"],target),target)
    if os.path.lexists(root/pub.MANIFEST):
        if reg.read(root/pub.MANIFEST)!=manifest:
            raise Error("Captured configuration differs from reviewed manifest")
    elif current!=manifest["before"]:
        raise Error("Configuration changed before durable capture")
    role=guard.verify(config)
    marker=review["legacy_write_intent"]
    risk=review["recovery_data"]=="verified-reserve"
    if role=="new" and (not risk or marker is not None or current!=manifest["after"]):
        raise Error("Unexpected new-role permission or configuration")
    if role=="legacy" and ((risk and marker is None) or
                           current!=(target if marker is not None else manifest["before"])):
        raise Error("Unexpected legacy-role permission or configuration")
    states,jobs,known,consumers,binds,network=quiet.observe(query,podman,allow_stopped=context["approved_ids"])
    if (jobs or not network or binds["blocking_bind_mounts"] or binds["unmatched_stopped_approval_count"]
            or binds["unreviewed_mount_types"]):
        raise Error("Rollback has queued jobs, unexpected consumers or network state")
    if known-(quiet.OLD_CONTAINERS|quiet.NEW_CONTAINERS) or (known&quiet.OLD_CONTAINERS and known&quiet.NEW_CONTAINERS):
        raise Error("Unexpected or simultaneous deployment containers")
    if (role=="legacy" and known&quiet.NEW_CONTAINERS or role=="new" and known&quiet.OLD_CONTAINERS):
        raise Error("Container inventory conflicts with permitted role")
    # Check exact loaded source and guard inventory even if an interrupted
    # publication left the manager awaiting reload. No foreign loaded unit
    # may be stopped or reloaded by this workflow.
    loaded={}
    normalized={}
    for unit in policy.UNITS:
        st=states[unit]
        if st["load"]=="not-found" and st["active"]=="inactive":
            if unit==tx.KEEP or current[policy.source_path(unit)] is not None and role is not None:
                raise Error("Expected loaded rollback unit missing")
            continue
        if st["load"]!="loaded" or st["active"] not in ("active","inactive","failed"):
            raise Error("Unrecognized rollback unit state")
        fragment=Path(query("show",unit,"-p","FragmentPath","--value"))
        source=query("show",unit,"-p","SourcePath","--value") or str(fragment)
        rel=policy.source_path(unit)
        if source!=str(config/rel):
            raise Error("Unexpected rollback loaded source")
        if unit in policy.GENERATED:
            rd=Path(os.environ["XDG_RUNTIME_DIR"])/"systemd"
            if fragment not in {rd/d/unit for d in ("generator","generator.early","generator.late")}:
                raise Error("Unexpected rollback generated fragment path")
        elif fragment!=config/rel:
            raise Error("Unexpected rollback native fragment path")
        dropins=query("show",unit,"-p","DropInPaths","--value").split()
        if unit!=tx.KEEP:
            own=str(guard.guard_path(config,unit))
            if dropins.count(own)!=1:
                raise Error("Rollback loaded guard missing or duplicated")
            dropins.remove(own)
            live_assert(config,unit,"legacy" if unit in tx.OLD else "new",permitted=role)
            policy.stop_scope(unit,query)
        if any(not d["reviewed_policy_matches"] for d in adoption_checks.dropin_summary(" ".join(dropins))):
            raise Error("Unexpected rollback loaded drop-in")
        if query("show",unit,"-p","UnitFileState","--value") not in ("static","generated"):
            raise Error("Unexpected rollback enablement")
        # A permitted role must have coherent independently reviewed
        # effective policy. Fenced partial publication may still need
        # reload; exact known disk sources and stop scope are mandatory.
        raw,_=cfg.read_file(fragment)
        loaded[unit]=cfg.preview.digest(raw)
        if role is not None:
            if query("show",unit,"-p","NeedDaemonReload","--value")!="no":
                raise Error("Rollback requires coherent loaded policy while a role is permitted")
            if unit in policy.GENERATED:
                normalized[unit]=policy.stage.normalized(raw.decode("utf-8"))
            elif current[rel] is None or raw!=pub.unpack(current[rel])[0]:
                raise Error("Rollback native fragment differs from reviewed source")
            policy.dependency_policy(unit,query,{u for u in policy.UNITS if current[policy.source_path(u)] is not None})
    if role is not None:
        old_switchback.match_generated(config,normalized)
    expected_named={}
    container_evidence={}
    for candidate in ("legacy","new"):
        volumes=(review["recovery_volumes"] if marker is not None else plan["source_volumes"]) if candidate=="legacy" else plan["source_volumes"]
        images=context["legacy_images"] if candidate=="legacy" else plan["candidate_images"]
        ipc=Path(os.environ["XDG_RUNTIME_DIR"])/("ai-contained-m2-ipc" if candidate=="legacy" else "ai-contained-ipc")
        for component,name in runtime.names_for(candidate).items():
            if name not in known:
                continue
            image=cfg.preview.normalize_id(podman("container","inspect","--format","{{.Image}}",name))
            rows=json.loads(podman("container","inspect","--format","{{json .Mounts}}",name))
            if image!=images[component] or not runtime.mount_policy(component,rows,volumes,ipc):
                raise Error("Rollback container image or mount identity differs")
            container_evidence[name]={"image":image,"mounts_sha256":canonical(rows)}
            for key in mapping.adoption.MOUNTS[component]:
                expected_named[volumes[key]]=name
    old_rollback.no_target_consumers(podman,storage.protected_names(podman,plan),
                                    context["approved_ids"],expected_named=expected_named)
    # Reserve ownership and durable archive evidence must exist before a
    # post-write rollback is approved. Exact inventory verification follows
    # fencing and stop. A prior legacy write intent prohibits pristine checks.
    if risk:
        for key,name in storage.reserve_names(plan).items():
            if (podman("volume","inspect","--format",'{{index .Labels "'+vol.LABEL+'"}}',name)!=plan["plan_sha256"]
                    or name!=review["recovery_volumes"][key]):
                raise Error("Rollback reserve ownership differs")
            reg.read(root/"archives"/(key+".json"))
        reg.read(root/"restore-receipt.json")
    if pub.inspect(config)!=current or guard.verify(config)!=role:
        raise Error("Rollback state changed during observation")
    return {"role":role,"configuration_sha256":canonical(current),"unit_states":states,
            "loaded_fragment_sha256":loaded,"containers":container_evidence,
            "recovery_volumes":review["recovery_volumes"],"legacy_write_possible":marker is not None,
            "model_volume_retained":True,"local_host_prerequisites_verified":True}
