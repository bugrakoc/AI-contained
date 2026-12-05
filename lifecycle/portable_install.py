# SPDX-License-Identifier: GPL-3.0-only
"""Clean-host M3 installer using local approved build receipts.

One local manifest, standard names, no historical M1/M2 migration records.
No automatic downloads or starts during installation.
"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from lifecycle import artifacts, preview, core_build, install_checks
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import migration_publication as pub, migration_stage as stage
from lifecycle import migration_activation_preview as activation
from lifecycle import migration_host_policy as policy, migration_switchback as switchback
from lifecycle import migration_diagnostics as diagnostic, migration_commands as commands
from lifecycle import migration_transaction as tx, migration_quiescence as quiet
from lifecycle import migration_runtime as runtime, migration_rollback as rollback
from lifecycle import migration_volume_backup as vol, adoption_checks, adoption_preview
from lifecycle import package_operations as ops, migration_mapping as mapping

Error = cfg.Error
MANIFEST = "installation.json"
VOLUMES = {key: "ai-contained-" + key for key in (*vol.KEYS, "models")}
SECRETS = tuple("ai-contained-" + key for key in ("webui-key", "admin-email", "admin-password", "execution-key"))
NETWORK = "ai-contained-net"
NETWORK_UNIT = "ai-contained-network.service"
UNITS = tx.NEW + (NETWORK_UNIT,)
NAMES = runtime.names_for("new")
LABEL = "io.ai-contained.installation"
PATHS = frozenset(prefix+name for name,prefix in preview.TARGETS.items())


def path_for_unit(unit):
    return "containers/systemd/ai-contained.network" if unit == NETWORK_UNIT else policy.source_path(unit)


def sources(config):
    cfg.safe_dir(config)
    return {rel: pub.record(*cfg.read_file(config / rel)) if os.path.lexists(config / rel) else None
            for rel in sorted(PATHS)}


def render(config, images, mode, volumes=None):
    files = preview.render({k: {"id": v} for k,v in images.items()}, mode, config)
    rel = path_for_unit("ai-contained-execution.service")
    files[rel] = pub.record(activation.amendment(files[rel]["content"].encode()), 0o600)
    volumes = VOLUMES if volumes is None else mapping.checked(volumes, portable=True)
    if volumes != VOLUMES:
        changes = mapping.remap(pub.components(files, "new"), "new", VOLUMES, volumes, portable=True)
        for rel, content in changes.items():
            files[rel] = pub.record(content.encode(), pub.unpack(files[rel])[1])
    # One cooperative start permit, not a migration registry or journal.
    permit = str(permit_path(config))
    for unit in tx.NEW:
        rel = path_for_unit(unit)
        data, mode = pub.unpack(files[rel])
        if data.count(b"[Unit]\n") != 1:
            raise Error("Unexpected application unit template")
        files[rel] = pub.record(data.replace(b"[Unit]\n",
            ("[Unit]\nAssertPathExists="+permit+"\n").encode(),1), mode)
    return files


def permit_path(config):
    return config / "ai-contained/m3/start.permit"


def permit_state(config):
    path = permit_path(config)
    if not os.path.lexists(path):
        return False
    if cfg.read_file(path, private=True) != (b"", 0o600):
        raise Error("Invalid portable startup permit")
    return True


def fence(config):
    if permit_state(config):
        path = permit_path(config)
        path.unlink()
        cfg.sync_dir(path.parent)


def permit(config):
    if not permit_state(config):
        cfg.write_exclusive(permit_path(config), b"")


def validate_manifest(root, value, podman):
    if (not isinstance(value, dict)
            or set(value) != {"schema", "identity", "mode", "images", "previous", "files", "namespace", "volumes", "package_slots"}
            or value["schema"] != 1 or not isinstance(value["identity"], str) or not reg.ID.fullmatch(value["identity"])
            or value["mode"] not in ("cpu", "nvidia")
            or set(value["images"]) != set(NAMES) or set(value["previous"]) != set(NAMES)
            or set(value["files"]) != PATHS or not reg.valid_digest(value["namespace"])):
        raise Error("Invalid portable installation manifest")
    if (not isinstance(value["package_slots"],dict)
            or not set(value["package_slots"]) <= {value["images"]["execution"],value["previous"]["execution"]}
            or any(not reg.valid_digest(k) or not reg.valid_digest(v) for k,v in value["package_slots"].items())):
        raise Error("Invalid selected package slot references")
    mapping.checked(value["volumes"], portable=True)
    from lifecycle import portable_data
    portable_data.validate_mapping(root, value)
    for component, image in value["images"].items():
        if component=="execution" and image in value["package_slots"]:
            from lifecycle import portable_packages
            portable_packages.image_base(root,value,image,podman)
        else:
            artifacts.read(root, image, component, podman)
        previous = value["previous"][component]
        if previous is not None:
            if previous == image or not reg.valid_digest(previous):
                raise Error("Invalid previous image selection")
        rel = path_for_unit(NAMES[component] + ".service")
        data, _ = pub.unpack(value["files"][rel])
        if data.splitlines().count(("Image="+image).encode()) != 1:
            raise Error("Manifest source does not select the recorded image")
    for record in value["files"].values():
        pub.unpack(record)
    return value


def initial_review(root, config, mode, images, inventory, query, podman, system_query):
    if os.path.lexists(root / MANIFEST) or os.path.lexists(root / "backups/migration-transactions"):
        raise Error("Existing local installation or migration records")
    if any(os.path.lexists(config / rel) for rel in cfg.OLD | PATHS):
        raise Error("Existing project source collision")
    if os.path.lexists(config / "ai-contained/m3-deployment") or os.path.lexists(permit_path(config)):
        raise Error("Existing migration guard")
    for component, image in images.items():
        artifacts.read(root, image, component, podman)
    if len(set(images.values())) != len(NAMES):
        raise Error("Component images must be distinct")
    inv = inventory()
    if any(inv["units"].values()) or any(inv["volumes"].values()) or any(inv["containers"].values()) or any(inv["secrets_present"].values()) or inv["network_present"] or inv["legacy_extra_units"] or inv["reserved_name_collisions"]:
        raise Error("Existing legacy or standard project footprint")
    files = render(config, images, mode)
    _, blockers = install_checks.checks(system_query, podman, mode, inv, config, files)
    if blockers:
        raise Error("; ".join(blockers))
    if any(query("show", unit, "-p", "LoadState", "--value") != "not-found" for unit in tx.OLD):
        raise Error("Existing loaded legacy unit")
    if any(os.path.lexists(config / "systemd/user" / (unit+".d")) for unit in UNITS):
        raise Error("Existing project unit drop-in")
    rollback.no_target_consumers(podman, set(VOLUMES.values()), [])
    return ops.seal({"schema": 1, "operation": "install", "mode": mode, "images": images,
                     "files": files, "namespace": vol.namespace_digest(podman),
                     "volumes": VOLUMES, "secrets_created": list(SECRETS),
                     "starts_deployment": False, "network_downloads": False})


def create_secret(name, value):
    # Secret contents travel only via stdin, never argv, stdout, a log or a
    # temporary plaintext file. Podman uses its existing local secret store.
    result = subprocess.run(("podman", "--remote=false", "secret", "create", name, "-"),
                            input=value.encode(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=60, check=False)
    if result.returncode:
        raise Error("Secret creation failed: " + name)


def mkdir_sources(config, rel):
    path = config / rel
    missing = []
    parent = path.parent
    while not os.path.lexists(parent):
        missing.append(parent)
        parent = parent.parent
    cfg.safe_dir(parent)
    for directory in reversed(missing):
        directory.mkdir(mode=0o700)
        cfg.sync_dir(directory.parent)
    cfg.safe_dir(path.parent)
    return path


def prepare_model_store(podman, root, run):
    path, _ = vol.path_for(podman, VOLUMES["models"])
    code = ("import os,sys; from pathlib import Path; p=Path(sys.argv[1]); "
            "assert os.getuid()==0 and p.resolve()==p and not any(p.iterdir()); "
            "[(p/n).mkdir(mode=0o755) for n in ('blobs','manifests','manifests-v2')]")
    run(("podman", "--remote=false", "unshare", "python3", "-I", "-B", "-c", code, str(path)), root, 60)


def install(root, config, reviewed, podman, query, email, password, *,
            run=commands.invoke, secret_create=create_secret, nonce=secrets.token_hex):
    if not email or "@" not in email or any(c.isspace() for c in email) or len(email)>254:
        raise Error("Valid administrator email required")
    if len(password.encode())<12 or len(password.encode())>72 or any(c in password for c in ("\x00","\r","\n")):
        raise Error("Administrator password must be 12–72 UTF-8 bytes, no line breaks")
    artifacts.private_directory(root)
    identity = nonce(16)
    if not reg.ID.fullmatch(identity):
        raise Error("Invalid installation identity")
    value = {"schema": 1, "identity": identity, "mode": reviewed["mode"], "images": reviewed["images"],
             "previous": {k: None for k in NAMES}, "files": reviewed["files"], "namespace": reviewed["namespace"],
             "volumes": dict(VOLUMES), "package_slots": {}}
    try:
        for name in VOLUMES.values():
            if name in quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
                raise Error("Volume collision: " + name)
            if run(("podman","--remote=false","volume","create","--label",LABEL+"="+identity,name),root,120)!=name:
                raise Error("Volume creation mismatch")
        for name in VOLUMES.values():
            if podman("volume","inspect","--format",'{{index .Labels "'+LABEL+'"}}',name) != identity:
                raise Error("Fresh volume ownership mismatch")
        rollback.no_target_consumers(podman,set(VOLUMES.values()),[])
        prepare_model_store(podman, root, run)
        for name, secret in zip(SECRETS, (secrets.token_urlsafe(48), email, password, secrets.token_urlsafe(48))):
            if name in quiet.names(podman("secret", "ls", "--format", "{{.Name}}")):
                raise Error("Secret collision: " + name)
            secret_create(name, secret)
        for rel, record in sorted(value["files"].items()):
            stage.atomic_install(mkdir_sources(config, rel), *pub.unpack(record))
        run(("systemctl","--user","daemon-reload"),root,60)
        verify_loaded(config, value, query)
        stopped(podman, query, value)
        reg.write(root / MANIFEST, value)
        return value
    except BaseException as error:
        diagnostic.note(error, "Installation aborted. No automatic deletion or startup. Inspect newly created local resources before retry.")
        raise


def run_install(root, config, mode, images, inventory, query, podman, system_query, host_check,
                ask, credentials, show, *, apply=False, interactive=False, lock=diagnostic.lock_runtime):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        return initial_review(root, config, mode, images, inventory, query, podman, system_query)
    with lock():
        reviewed = current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed, "INSTALL", ask, show, interactive=interactive)
    email, password = credentials()
    with lock():
        if current() != reviewed:
            raise Error("Installation plan changed")
        install(root, config, reviewed, podman, query, email, password)
    show({"operation": "install", "outcome": "passed", "deployment_state": "stopped",
          "url": "http://127.0.0.1:18080", "network_downloads": False})
    return 0


def verify_loaded(config, value, query):
    if sources(config) != value["files"]:
        raise Error("Installed source bytes differ")
    generated = {}
    fragments = []
    directory = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd"
    for unit in UNITS:
        rel = path_for_unit(unit)
        if (query("show",unit,"-p","LoadState","--value") != "loaded"
                or query("show",unit,"-p","NeedDaemonReload","--value") != "no"
                or query("show",unit,"-p","UnitFileState","--value") not in ("generated","static")):
            raise Error("Unexpected loaded unit policy: " + unit)
        fragment = Path(query("show",unit,"-p","FragmentPath","--value"))
        source = query("show",unit,"-p","SourcePath","--value") or str(fragment)
        if source != str(config/rel):
            raise Error("Unexpected unit source: " + unit)
        if any(not d["reviewed_policy_matches"] for d in adoption_checks.dropin_summary(query("show",unit,"-p","DropInPaths","--value"))):
            raise Error("Unreviewed unit drop-in")
        data,_ = cfg.read_file(fragment)
        if rel.startswith("containers/systemd/"):
            if fragment not in {directory/d/unit for d in ("generator","generator.early","generator.late")}:
                raise Error("Unexpected generator path")
            generated[unit] = stage.normalized(data.decode())
        elif fragment != config/rel or data != pub.unpack(value["files"][rel])[0]:
            raise Error("Unexpected native unit bytes")
        if unit != NETWORK_UNIT:
            policy.stop_scope(unit, query)
            for prop in ("WantedBy", "RequiredBy", "Triggers", "TriggeredBy"):
                if set(query("show",unit,"-p",prop,"--value").split()) - set(tx.NEW):
                    raise Error("Unexpected external startup dependency")
        fragments.append(str(fragment))
    if not policy.match_generated(config,generated) or not policy.native_verify(fragments):
        raise Error("Effective unit verification failed")
    return True


def volumes_of(value):
    return value["volumes"]


def check_resources(podman, value):
    if vol.namespace_digest(podman) != value["namespace"]:
        raise Error("Rootless namespace changed")
    from lifecycle import manual_restore, portable_data
    volumes = mapping.checked(volumes_of(value), portable=True)
    for key, name in volumes.items():
        if name == VOLUMES[key]:
            label, identity = LABEL, value["identity"]
        else:
            prefix, suffix = portable_data.PREFIX, "-" + key
            identity = name[len(prefix):-len(suffix)]
            if not mapping.TOKEN.fullmatch(identity) or name != prefix + identity + suffix:
                raise Error("Unexpected restored volume name: "+name)
            label = manual_restore.LABEL
        if podman("volume","inspect","--format",'{{index .Labels "'+label+'"}}',name) != identity:
            raise Error("Volume ownership mismatch: "+name)
    if not set(SECRETS) <= quiet.names(podman("secret","ls","--format","{{.Name}}")):
        raise Error("Retained secrets missing")


def snapshot(podman, query, value):
    if any(query("show",unit,"-p","ActiveState","--value") != "inactive" for unit in tx.OLD):
        raise Error("Legacy role active")
    jobs = query("list-jobs","--no-legend","--no-pager","--plain")
    if quiet.jobs(jobs) or any(line.split()[1] == NETWORK_UNIT for line in jobs.splitlines()):
        raise Error("Project systemd jobs queued")
    known = quiet.names(podman("ps","--all","--format","{{.Names}}")) & quiet.KNOWN
    if known-set(NAMES.values()):
        raise Error("Unexpected legacy container")
    states = {unit:query("show",unit,"-p","ActiveState","--value") for unit in tx.NEW}
    if any(state not in ("active","inactive","failed") for state in states.values()):
        raise Error("Deployment transitioning")
    for component,name in NAMES.items():
        if name in known and preview.normalize_id(podman("container","inspect","--format","{{.Image}}",name)) != value["images"][component]:
            raise Error("Running image differs: "+component)
    if not known and all(v=="inactive" for v in states.values()):
        return "stopped"
    if known==set(NAMES.values()) and all(v=="active" for v in states.values()) and all(
            podman("container","inspect","--format","{{.State.Status}} {{.State.Health.Status}}",name)=="running healthy" for name in known):
        return "active"
    return "degraded"


def stopped(podman, query, value):
    if snapshot(podman,query,value)!="stopped":
        raise Error("Deployment not fully stopped")
    check_resources(podman,value)
    rollback.no_target_consumers(podman,set(volumes_of(value).values()),[])
    if query("show", NETWORK_UNIT, "-p", "ActiveState", "--value") not in ("active","inactive"):
        raise Error("Network service transitioning or failed")
    return True


def check_network(podman, *, active=False):
    names=quiet.names(podman("network","ls","--format","{{.Name}}"))
    if NETWORK not in names:
        if active:
            raise Error("Internal network missing")
        return
    net=json.loads(podman("network","inspect","--format","{{json .Subnets}}",NETWORK))
    if (not isinstance(net,list) or len(net)!=1 or not isinstance(net[0],dict)
            or net[0].get("subnet")!="10.203.71.0/29" or net[0].get("gateway")!="10.203.71.1"
            or any(podman("network","inspect","--format","{{."+field+"}}",NETWORK)!=wanted
                   for field,wanted in (("Internal","true"),("DNSEnabled","false"),("IPv6Enabled","false")))):
        raise Error("Internal network policy differs")
    expected={NAMES["inference"],NAMES["webui"]} if active else set()
    if quiet.names(podman("ps","--all","--filter","network="+NETWORK,"--format","{{.Names}}"))!=expected:
        raise Error("Unexpected internal network membership")


def live(root, config, value, query, podman, *, run=commands.invoke):
    def check():
        if not permit_state(config) or sources(config)!=value["files"]:
            raise Error("Startup authorization or configuration changed")
        check_resources(podman,value)
        if snapshot(podman,query,value) not in ("active","degraded"):
            raise Error("Deployment not running")
        if any(query("show",unit,"-p","ActiveState","--value")!="active" for unit in UNITS):
            raise Error("Incomplete active unit set")
        check_network(podman,active=True)
        expected={volumes_of(value)[k]:NAMES[c] for c,mounts in adoption_preview.MOUNTS.items() for k in mounts}
        rollback.no_target_consumers(podman,set(volumes_of(value).values()),[],expected_named=expected)
    return runtime.validate_components(root,"new",NAMES,value["images"],volumes_of(value),
        Path(os.environ["XDG_RUNTIME_DIR"])/"ai-contained-ipc",query,podman,check,
        mode=value["mode"],network_name=NETWORK,allow_empty_models=True,run=run)


def read_installation(root, config, podman, *, allow_detached=False):
    cfg.safe_dir(root,private=True)
    value=validate_manifest(root,reg.read(root/MANIFEST),podman)
    if render(config,value["images"],value["mode"],volumes_of(value))!=value["files"]:
        raise Error("Manifest configuration differs from reviewed templates")
    actual = sources(config)
    if actual != value["files"]:
        from lifecycle import portable_data
        if not allow_detached:
            raise Error("Installed configuration detached or differs; inspect status before mutation")
        portable_data.allowed_mixture(actual, value["files"])
    permit_state(config)
    check_resources(podman,value)
    return value


def routine(root,config,operation,query,podman,system_query,host_check,ask,show, *,
            component=None,image=None,slot=None,container_exists=None,apply=False,interactive=False,lock=diagnostic.lock_runtime,run=commands.invoke):
    if operation not in ("status","start","stop","repair","backup","update","rollback-image","select-restore","activate"):
        raise Error("Unsupported portable lifecycle operation")
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        from lifecycle import portable_data
        value=read_installation(root,config,podman,allow_detached=operation=="status")
        configuration_state=portable_data.detached_state(config,value)
        if configuration_state=="installed":
            verify_loaded(config,value,query)
        state=snapshot(podman,query,value)
        if operation=="start" and state!="stopped":
            raise Error("Start requires a stopped deployment; use repair")
        if operation in ("start","repair","update","rollback-image","select-restore","activate") and install_checks.hardware(system_query,value["mode"])[1]:
            raise Error("Startup hardware prerequisites not satisfied")
        desired = value
        smoke = None
        if operation in ("update","rollback-image"):
            if state != "active" and operation == "update":
                raise Error("Update requires a healthy current deployment")
            desired = replace_image(root,value,component,image,operation,podman)
        elif operation=="select-restore":
            desired=portable_data.selection(root,config,value,slot,podman)
        elif operation=="activate":
            if state not in ("active","stopped"):
                raise Error("Repair degraded deployment before package activation")
            from lifecycle import portable_packages
            selected,smoke=portable_packages.activation(root,value,slot,podman)
            desired=replace_image(root,value,"execution",selected,"activate",podman,
                                  package_slot=slot if smoke else None)
        return ops.seal({"schema":1,"operation":operation,"deployment_state":state,
                         "images":value["images"],"target_images":desired["images"],
                         "configuration_state":configuration_state,"startup_permitted":permit_state(config),
                         "volumes":volumes_of(value),"target_volumes":volumes_of(desired),
                         "previous_images":desired["previous"],
                         "configuration_sha256":core_build.canonical(value),
                         "backup_before_switch":operation in ("update","rollback-image"),
                         "candidate_smoke":smoke,
                         "persistent_data_deletion":False,"network_downloads":False}),value,desired
    with lock():
        reviewed,value,desired=current()
    if operation=="status" or not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed,operation.upper(),ask,show,interactive=interactive)
    with lock():
        if current()!=(reviewed,value,desired):
            raise Error("Operation plan changed")
        if reviewed["candidate_smoke"] is not None:
            from lifecycle import candidate_qualification
            if container_exists is None:
                raise Error("Disposable container existence adapter required")
            if candidate_qualification.smoke(reviewed["candidate_smoke"],podman,container_exists,show):
                raise Error("Candidate smoke failed; deployment unchanged")
            if current()!=(reviewed,value,desired):
                raise Error("Activation plan changed during qualification")
        fence(config)
        if reviewed["deployment_state"]!="stopped":
            run(("systemctl","--user","stop",*tx.NEW),root,600)
        stopped(podman,query,value)
        backup = None
        if operation in ("backup","update","rollback-image"):
            backup = create_backup(root,value,podman,query,run)
        if operation in ("stop","backup"):
            report={"passed":True,"deployment_state":"stopped"}
        else:
            changed = desired != value
            try:
                if changed:
                    if operation=="select-restore":
                        from lifecycle import portable_data
                        stopped(podman,query,desired)
                        portable_data.switch_data_sources(config,value,desired,lambda: stopped(podman,query,value))
                    else:
                        switch_source(config,value,desired)
                    run(("systemctl","--user","daemon-reload"),root,60)
                verify_loaded(config,desired,query)
                check_network(podman)
                permit(config)
                run(("systemctl","--user","start",tx.NEW[0]),root,600)
                report=live(root,config,desired,query,podman,run=run)
                if changed:
                    reg.replace(root/MANIFEST,value,desired)
            except BaseException as error:
                try:
                    fence(config)
                    observed = sources(config)
                    if observed == desired["files"]:
                        verify_loaded(config,desired,query)
                        run(("systemctl","--user","stop",*tx.NEW),root,600)
                        stopped(podman,query,desired)
                        if changed and reg.read(root/MANIFEST)==value:
                            if operation=="select-restore":
                                portable_data.switch_data_sources(config,desired,value,lambda: stopped(podman,query,desired))
                            else:
                                switch_source(config,desired,value)
                            run(("systemctl","--user","daemon-reload"),root,60)
                    elif observed == value["files"]:
                        stopped(podman,query,value)
                    elif operation=="select-restore" and reg.read(root/MANIFEST)==value:
                        stopped(podman,query,value)
                        portable_data.switch_data_sources(config,desired,value,lambda: stopped(podman,query,value))
                        run(("systemctl","--user","daemon-reload"),root,60)
                    else:
                        raise Error("Unexpected source bytes")
                    diagnostic.note(error,"Deployment stopped; no fallback started. Data may have changed during startup; backup retained.")
                except BaseException as failure:
                    diagnostic.note(error,"Stopped state or source reversal unverified: "+diagnostic.detail(failure))
                raise
        show({"operation":operation,"outcome":"passed","runtime":report,
              "backup":backup,"images":desired["images"],"previous_images":desired["previous"],
              "volumes":volumes_of(desired),
              "persistent_data_preserved":True})
    return 0


def replace_image(root, value, component, image, operation, podman, *, package_slot=None):
    if component not in NAMES:
        raise Error("Select an explicit component")
    if operation == "rollback-image":
        image = value["previous"][component]
    if image is None or image == value["images"][component]:
        raise Error("No different image selected")
    slots=dict(value["package_slots"])
    if component=="execution" and operation=="rollback-image" and image in slots:
        from lifecycle import portable_packages
        portable_packages.image_base(root,value,image,podman)
    elif package_slot is not None and operation=="activate" and component=="execution":
        # Only the reviewed activation caller supplies the already verified slot.
        slots[image]=package_slot
    else:
        artifacts.read(root,image,component,podman)
        if component=="execution":
            slots.pop(image,None)
    rel = path_for_unit(NAMES[component]+".service")
    raw, mode = pub.unpack(value["files"][rel])
    old = ("Image="+value["images"][component]+"\n").encode()
    if raw.count(old)!=1:
        raise Error("Ambiguous image directive")
    files = dict(value["files"], **{rel:pub.record(raw.replace(old,("Image="+image+"\n").encode()),mode)})
    previous = None if operation=="rollback-image" else value["images"][component]
    images=dict(value["images"],**{component:image})
    previous_images=dict(value["previous"],**{component:previous})
    slots={k:v for k,v in slots.items() if k in (images["execution"],previous_images["execution"])}
    return dict(value,images=images,previous=previous_images,package_slots=slots,files=files)


def switch_source(config,before,after):
    if permit_state(config) or sources(config)!=before["files"]:
        raise Error("Source changed or deployment not fenced before image switch")
    changed = [rel for rel in PATHS if before["files"][rel]!=after["files"][rel]]
    if len(changed)!=1 or changed[0] not in {path_for_unit(n+".service") for n in NAMES.values()}:
        raise Error("Only one component image can be switched")
    rel=changed[0]
    raw,mode=pub.unpack(before["files"][rel])
    data,new_mode=pub.unpack(after["files"][rel])
    if new_mode!=mode:
        raise Error("Source mode changed")
    switchback.replace_exact(config/rel,raw,mode,data)


def create_backup(root,value,podman,query,run):
    directory=Path(tempfile.mkdtemp(prefix="portable-backup-",dir=root))
    cfg.sync_dir(root)
    def check():
        return stopped(podman,query,value)
    def scoped(*args):
        if args[:5]==("unshare","python3","-B","-c",vol.WORKER):
            if len(args)!=10 or args[5]!=str(vol.ROOT) or args[6] not in ("create","verify"):
                raise Error("Unexpected archive invocation")
            key=Path(args[8]).stem
            if key not in vol.KEYS or Path(args[8])!=directory/"archives"/(key+".tar"):
                raise Error("Unexpected archive path")
            check()
            if Path(args[7])!=vol.path_for(podman,volumes_of(value)[key])[0]:
                raise Error("Unexpected archive source")
            return run(("podman","--remote=false",*args),root,1800)
        return podman(*args)
    class LocalBackups(vol.Backups):
        def source(self,key):
            return vol.path_for(self.podman,volumes_of(value)[key])
    worker=LocalBackups(directory,scoped,check,value["namespace"],core_build.canonical(value))
    worker.create()
    if worker.verify() is not True:
        raise Error("Backup verification failed")
    reg.write(directory/"backup.json",{"schema":1,"installation":value,"archives":worker.receipts,
                                        "models_and_secrets_archived":False})
    return directory.name


def retention_plan(root, config, image, query, podman):
    value=read_installation(root,config,podman)
    verify_loaded(config,value,query)
    snapshot(podman,query,value)
    if not reg.valid_digest(image):
        raise Error("Select a full immutable image ID")
    protected=set(value["images"].values()) | {i for i in value["previous"].values() if i}
    # Backups may require their original image versions. Retain those too.
    for directory in sorted(root.glob("portable-backup-*")):
        cfg.safe_dir(directory,private=True)
        if not os.path.lexists(directory/"backup.json"):
            raise Error("Incomplete backup retained; inspect before image removal")
        record=reg.read(directory/"backup.json")
        protected.update(record["installation"]["images"].values())
        protected.update(i for i in record["installation"]["previous"].values() if i)
    from lifecycle import cache_inventory
    # Protect package-referenced base images using durable receipt evidence.
    # Historical stage device/inode numbers are not image references.
    # Invalid receipts and unresolved operations still block retirement;
    # the exact image/tag/consumer checks below authorize only image removal.
    cache=cache_inventory.inventory(ops.cache_path(),root/"unused-historical-cache",
                                    receipt_only=True)
    if cache["blockers"]:
        raise Error("Package cache evidence requires inspection before image retirement")
    protected.update(row["installation"]["base"]["image_id"] for row in cache["slots"] if "installation" in row)
    if image in protected:
        raise Error("Image protected by current, previous, package or backup configuration")
    if os.path.lexists(root/"backups/migration-transactions"):
        raise Error("Historical migration image retention is separate")
    candidates=[r for r in artifacts.list_records(root,podman) if r["image_id"]==image]
    if len(candidates)!=1:
        raise Error("Image lacks exact local build receipt")
    row=candidates[0]
    receipt=artifacts.read(root,image,row["component"],podman)
    tag=receipt["plan"]["candidate"]
    tags=json.loads(podman("image","inspect","--format","{{json .RepoTags}}",image))
    if tags != [tag] or not tag.startswith("localhost/ai-contained-"+row["component"]+":m3-"):
        raise Error("Image has unexpected or additional tags; retain it")
    if preview.normalize_id(podman("image","inspect","--format","{{.Id}}",tag))!=image:
        raise Error("Owned tag identity changed")
    if podman("ps","--all","--filter","ancestor="+image,"--format","{{.Names}}"):
        raise Error("Image has container consumers")
    return ops.seal({"schema":1,"operation":"remove-image","image":image,"tag":tag,
                     "component":row["component"],"protected_images":sorted(protected),
                     "force":False,"prune_parents":False,"persistent_data_deletion":False})


def remove_image(root,config,image,query,podman,host_check,ask,show,*,
                 apply=False,interactive=False,lock=diagnostic.lock_runtime,run=commands.invoke):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        return retention_plan(root,config,image,query,podman)
    with lock():
        reviewed=current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed,"REMOVE-IMAGE",ask,show,interactive=interactive)
    with lock():
        if current()!=reviewed:
            raise Error("Image retirement plan changed")
        # No force, global prune, container removal or parent-image pruning.
        run(("podman","--remote=false","image","rm","--no-prune",image),root,120)
        show({"operation":"remove-image","outcome":"passed","image":image,"receipt_retained":True})
    return 0
