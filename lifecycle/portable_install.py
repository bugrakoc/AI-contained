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
import time

from lifecycle import artifacts, preview, core_build, install_checks
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import migration_publication as pub, migration_stage as stage
from lifecycle import migration_activation_preview as activation
from lifecycle import migration_host_policy as policy, migration_switchback as switchback
from lifecycle import migration_diagnostics as diagnostic, migration_commands as commands
from lifecycle import migration_transaction as tx, migration_quiescence as quiet
from lifecycle import migration_runtime as runtime, migration_rollback as rollback
from lifecycle import migration_volume_backup as vol, adoption_checks, adoption_preview
from lifecycle import package_operations as ops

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


def render(config, images, mode):
    files = preview.render({k: {"id": v} for k,v in images.items()}, mode, config)
    rel = path_for_unit("ai-contained-execution.service")
    files[rel] = pub.record(activation.amendment(files[rel]["content"].encode()), 0o600)
    return files


def validate_manifest(root, value, podman):
    if (not isinstance(value, dict)
            or set(value) != {"schema", "identity", "mode", "images", "previous", "files", "namespace"}
            or value["schema"] != 1 or not reg.ID.fullmatch(value["identity"])
            or value["mode"] not in ("cpu", "nvidia")
            or set(value["images"]) != set(NAMES) or set(value["previous"]) != set(NAMES)
            or set(value["files"]) != PATHS or not reg.valid_digest(value["namespace"])):
        raise Error("Invalid portable installation manifest")
    for component, image in value["images"].items():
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
    if os.path.lexists(config / "ai-contained/m3-deployment"):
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
    if len(password)<12 or len(password.encode())>72 or any(c in password for c in ("\x00","\r","\n")):
        raise Error("Administrator password must be 12–72 UTF-8 bytes, no line breaks")
    artifacts.private_directory(root)
    identity = nonce(16)
    if not reg.ID.fullmatch(identity):
        raise Error("Invalid installation identity")
    value = {"schema": 1, "identity": identity, "mode": reviewed["mode"], "images": reviewed["images"],
             "previous": {k: None for k in NAMES}, "files": reviewed["files"], "namespace": reviewed["namespace"]}
    try:
        for name in VOLUMES.values():
            if name in quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
                raise Error("Volume collision: " + name)
            if run(("podman","--remote=false","volume","create","--label",LABEL+"="+identity,name),root,120)!=name:
                raise Error("Volume creation mismatch")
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


def check_resources(podman, value):
    if vol.namespace_digest(podman) != value["namespace"]:
        raise Error("Rootless namespace changed")
    for name in VOLUMES.values():
        if podman("volume","inspect","--format",'{{index .Labels "'+LABEL+'"}}',name) != value["identity"]:
            raise Error("Volume ownership mismatch: "+name)
    if not set(SECRETS) <= quiet.names(podman("secret","ls","--format","{{.Name}}")):
        raise Error("Retained secrets missing")


def snapshot(podman, query, value):
    if any(query("show",unit,"-p","ActiveState","--value") != "inactive" for unit in tx.OLD):
        raise Error("Legacy role active")
    if quiet.jobs(query("list-jobs","--no-legend","--no-pager","--plain")):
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
    rollback.no_target_consumers(podman,set(VOLUMES.values()),[])
    return True


def live(root, config, value, query, podman, *, run=commands.invoke):
    def check():
        check_resources(podman,value)
        if snapshot(podman,query,value) not in ("active","degraded"):
            raise Error("Deployment not running")
        if any(query("show",unit,"-p","ActiveState","--value")!="active" for unit in UNITS):
            raise Error("Incomplete active unit set")
        if set(podman("ps","--all","--filter","network="+NETWORK,"--format","{{.Names}}").splitlines())!={NAMES["inference"],NAMES["webui"]}:
            raise Error("Unexpected internal network membership")
        net=json.loads(podman("network","inspect","--format","{{json .Subnets}}",NETWORK))
        if (len(net)!=1 or net[0].get("subnet")!="10.203.71.0/29" or net[0].get("gateway")!="10.203.71.1"
                or any(podman("network","inspect","--format","{{."+field+"}}",NETWORK)!=wanted
                       for field,wanted in (("Internal","true"),("DNSEnabled","false"),("IPv6Enabled","false")))):
            raise Error("Internal network policy differs")
        expected={VOLUMES[k]:NAMES[c] for c,mounts in adoption_preview.MOUNTS.items() for k in mounts}
        rollback.no_target_consumers(podman,set(VOLUMES.values()),[],expected_named=expected)
    return runtime.validate_components(root,"new",NAMES,value["images"],VOLUMES,
        Path(os.environ["XDG_RUNTIME_DIR"])/"ai-contained-ipc",query,podman,check,
        mode=value["mode"],network_name=NETWORK,allow_empty_models=True,run=run)


def read_installation(root, config, podman):
    cfg.safe_dir(root,private=True)
    value=validate_manifest(root,reg.read(root/MANIFEST),podman)
    if sources(config)!=value["files"]:
        raise Error("Installed configuration differs from manifest; inspect before mutation")
    check_resources(podman,value)
    return value


def routine(root,config,operation,query,podman,system_query,host_check,ask,show, *,
            apply=False,interactive=False,lock=diagnostic.lock_runtime,run=commands.invoke):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        value=read_installation(root,config,podman)
        verify_loaded(config,value,query)
        state=snapshot(podman,query,value)
        if operation=="start" and state!="stopped":
            raise Error("Start requires a stopped deployment; use repair")
        if operation in ("start","repair") and install_checks.hardware(system_query,value["mode"])[1]:
            raise Error("Startup hardware prerequisites not satisfied")
        return ops.seal({"schema":1,"operation":operation,"deployment_state":state,
                         "images":value["images"],"configuration_sha256":core_build.canonical(value),
                         "persistent_data_deletion":False,"network_downloads":False}),value
    with lock():
        reviewed,value=current()
    if operation=="status" or not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed,operation.upper(),ask,show,interactive=interactive)
    with lock():
        if current()!=(reviewed,value):
            raise Error("Operation plan changed")
        if reviewed["deployment_state"]!="stopped":
            run(("systemctl","--user","stop",*tx.NEW),root,600)
        stopped(podman,query,value)
        if operation=="stop":
            report={"passed":True,"deployment_state":"stopped"}
        else:
            verify_loaded(config,value,query)
            try:
                run(("systemctl","--user","start",tx.NEW[0]),root,600)
                report=live(root,config,value,query,podman,run=run)
            except BaseException as error:
                try:
                    verify_loaded(config,value,query)
                    run(("systemctl","--user","stop",*tx.NEW),root,600)
                    stopped(podman,query,value)
                except BaseException as failure:
                    diagnostic.note(error,"Stopped state unverified: "+diagnostic.detail(failure))
                raise
        show({"operation":operation,"outcome":"passed","runtime":report,
              "persistent_data_preserved":True})
    return 0
