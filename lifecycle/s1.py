# SPDX-License-Identifier: GPL-3.0-only
"""Unified S1/S2 lifecycle for disposable fresh Fedora installs.

No historical adoption, purge, package acquisition or cleanup.
Do not run against the existing deployment. The old CLI is retained on main.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import secrets
import sys
import time

from lifecycle import config as c, core_build
from lifecycle.host import Host, HostError, TARGET, MANIFEST, encode, write_new, scope

MODEL_INIT = ("import os,sys; from pathlib import Path; p=Path(sys.argv[1]); "
              "assert os.getuid()==0 and p.resolve()==p and p.is_dir() and not any(p.iterdir()); "
              "[(p/n).mkdir(mode=0o755) for n in ('blobs','manifests','manifests-v2')]")


def install_plan(host, value):
    files = c.render(value, host.config)
    report = host.preflight(value, files)
    return {"operation":"install", "configuration":value, "files":files,
            "secrets":c.secret_names(value), "preflight":report, "downloads":False,
            "deletes_data":False}


def credentials(email, password):
    if not email or "@" not in email or len(email)>254 or any(ch.isspace() for ch in email):
        raise HostError("Valid administrator email required")
    if not 12<=len(password.encode())<=72 or any(ch in password for ch in ("\0","\r","\n")):
        raise HostError("Administrator password must be 12–72 UTF-8 bytes, no line breaks")


def health(host, value, components, *, clock=time.monotonic, sleep=time.sleep):
    deadline = clock()+420
    while True:
        snapshot = host.snapshot(value)
        if all(snapshot[k]["unit"]=="active" and snapshot[k]["container"]
               and snapshot[k]["container"]["state"]=="running"
               and snapshot[k]["container"]["health"]=="healthy" for k in components):
            break
        if any(snapshot[k]["unit"]=="failed" for k in components) or clock()>=deadline:
            raise HostError("Component health was not established")
        sleep(2)
    host.resources(value)
    for component in components:
        host.container(value, component, running=True)
    return snapshot


def stop_checked(host, value, units):
    host.effective(value)
    # Missing software/credentials must not by themselves prevent safe stop.
    # Inspect identity/mounts before invoking generated stop commands.
    host.snapshot(value)
    host.system("stop", *units, timeout=180)
    for unit in units:
        if host.prop(unit, "ActiveState") not in ("inactive","failed"):
            raise HostError("Stop not established: " + unit)
    after = host.snapshot(value)
    for key, row in after.items():
        if TARGET in units or c.PREFIX+key+".service" in units:
            if row["unit"] not in ("inactive", "failed") or (
                    row["container"] and row["container"]["state"] not in ("exited", "stopped", "configured", "created")):
                raise HostError("Container stop not established: "+key)


def start_checked(host, value, units, components):
    host.effective(value)
    host.images(value)
    host.hardware(value["mode"])
    host.resources(value)
    host.snapshot(value)
    host.permit()
    host.system("start", *units, timeout=600)
    return health(host, value, components)


def apply_install(host, value, reviewed, ask, secret_input, *, lock=core_build.lock_runtime):
    if ask("INSTALL") is not True:
        raise HostError("Installation not authorized")
    email, password = secret_input()
    credentials(email, password)
    with lock():
        if install_plan(host, value)!=reviewed:
            raise HostError("Installation plan changed")
        try:
            for key in value["volumes"]:
                path = host.create_volume(value, key)
                if key=="models":
                    host.podman("unshare","python3","-I","-B","-c",MODEL_INIT,str(path))
            values = (secrets.token_urlsafe(48), email, password, secrets.token_urlsafe(48))
            for name, text in zip(c.secret_names(value), values):
                host.create_secret(name, text)
            for rel, text in reviewed["files"].items():
                write_new(host.config/rel, text.encode(), 0o700 if rel.endswith(".sh") else 0o600)
            write_new(host.manifest, encode(value))
            host.system("daemon-reload")
            host.effective(value)
            try:
                snapshot = start_checked(host,value,scope(value,None),tuple(value["images"]))
            except BaseException:
                try:
                    host.inhibit()
                    stop_checked(host,value,scope(value,None))
                except BaseException:
                    print("Startup failed; stopped or inhibited state unverified. Inspect manually.",
                          file=sys.stderr)
                raise
        except BaseException:
            # Deliberately do not delete any partially created resources.
            print("Installation incomplete; inspect retained resources. No automatic cleanup or adoption.",
                  file=sys.stderr)
            raise
        return {"outcome":"passed", "profile":value["profile"], "components":snapshot,
                "persistent_data_deleted":False,"downloads":False}


def operation_plan(host, operation, component=None):
    host.host_check()
    value = host.read()
    host.effective(value)
    snapshot = host.snapshot(value)
    units = scope(value,component)
    if operation in ("start","repair"):
        host.resources(value)
        host.images(value)
        host.hardware(value["mode"])
    components = tuple(value["images"]) if component is None else (component,)
    # Starting WebUI pulls its required services. Make that scope explicit.
    if component=="webui" and operation in ("start","repair"):
        components = tuple(value["images"])
    # Restart Execution while keeping the WebUI integration in a consistent
    # state; don't start WebUI if it was stopped before repair.
    if operation=="repair" and component=="execution" and snapshot["webui"]["unit"]=="active":
        units = ("ai-contained-webui.service", *units)
        components = ("execution","webui")
        if snapshot["inference"]["unit"]!="active":
            raise HostError("Start inference before repairing active WebUI/Execution")
    return {"operation":operation, "component":component, "configuration":value,
            "units":units, "verify_components":components, "observed":snapshot,
            "downloads":False,"deletes_data":False}


def routine(host, reviewed, *, lock=core_build.lock_runtime):
    operation, component = reviewed["operation"], reviewed["component"]
    if operation not in ("start","stop","repair"):
        raise HostError("Unsupported S1 operation")
    with lock():
        if operation_plan(host,operation,component)!=reviewed:
            raise HostError("Lifecycle plan changed")
        value=reviewed["configuration"]
        units=reviewed["units"]
        components=reviewed["verify_components"]
        if operation=="stop":
            stop_checked(host,value,units)
            return {"outcome":"passed","components":host.snapshot(value)}
        if operation=="repair":
            stop_checked(host,value,units)
            # Quadlet normally removes containers when stopped. Refuse any
            # residual rather than delete a container or data by guessing.
            for unit in units:
                for key in value["images"]:
                    if unit==c.PREFIX+key+".service" and host.container(value,key) is not None:
                        raise HostError("Stopped container residue; inspect before repair: "+key)
        else:
            for key in components:
                row=reviewed["observed"][key]
                if ((row["container"] and (row["container"]["state"]!="running" or row["unit"]!="active"))
                        or (row["unit"]=="active" and not row["container"])):
                    raise HostError("Container and unit state differ; inspect or repair: "+key)
        try:
            result=start_checked(host,value,units,components)
        except BaseException:
            # Scope stop to components that this operation started/restarted.
            # Preserve previously active, unaffected services. If containment
            # cannot be verified, report that rather than imply safe shutdown.
            affected=tuple(c.PREFIX+k+".service" for k in components
                           if c.PREFIX+k+".service" in units or
                           reviewed["observed"][k]["unit"]!="active")
            if TARGET in units:
                affected=(TARGET,*affected)
            try:
                if affected:
                    stop_checked(host,value,affected)
            except BaseException:
                print("Startup failed; stopped state unverified. Inspect systemd and Podman.",
                      file=sys.stderr)
            raise
        return {"outcome":"passed","components":result,"downloads":False,"deletes_data":False}


def show(value, as_json, stream=None):
    stream = sys.stdout if stream is None else stream
    if as_json:
        print(json.dumps(value,indent=2,sort_keys=True), file=stream)
        return
    if value.get("operation") in ("backup", "restore"):
        print(value["operation"].upper() + " " + value["backup"], file=stream)
        print("  Current state: " + value["observed"]["state"], file=stream)
        print("  Full stack will be stopped; restart if previously running.", file=stream)
        if value["operation"] == "backup":
            print("  Archive volumes: " + ", ".join(value["keys"]), file=stream)
            print("  Same-installation recovery only; no secret export or image layers.", file=stream)
        else:
            print("  Backup SHA-256: " + value["backup_sha256"], file=stream)
            prior = value["configuration"]["volumes"]
            for key, target in sorted(value["targets"].items()):
                old = prior.get(key, value["configuration"].get("retained_workspace"))
                print("  " + key + ": " + old + " -> " + target, file=stream)
            print("  Original volumes retained; current images and credentials unchanged.", file=stream)
        print("  No downloads or persistent-data deletion.", file=stream)
    elif value.get("operation") in ("update", "rollback-image") and "desired" in value:
        component = value["component"]
        print(value["operation"].upper() + " " + component, file=stream)
        print("  Current:  " + value["configuration"]["images"][component], file=stream)
        print("  Selected: " + value["desired"]["images"][component], file=stream)
        print("  Selected build plan: " + value["selected_build_plan"], file=stream)
        print("  Verified backup before switch: " + value["backup"]["backup"], file=stream)
        print("  Full stack will stop; restart if previously running.", file=stream)
        print("  Image rollback does not undo application data migrations.", file=stream)
        print("  Current data, volumes and images retained; no downloads.", file=stream)
    elif value.get("operation") in ("add", "remove") and "desired" in value:
        print(value["operation"].upper() + " EXECUTION", file=stream)
        print("  Profile: " + value["configuration"]["profile"] + " -> " + value["desired"]["profile"], file=stream)
        print("  Workspace: " + value["workspace"], file=stream)
        if value["operation"] == "add":
            print("  " + ("Reuse retained workspace." if value["reuse_workspace"] else "Create new workspace."), file=stream)
            print("  Image: " + value["desired"]["images"]["execution"], file=stream)
            print("  Create fresh dedicated Execution credential.", file=stream)
        else:
            print("  Remove Execution runtime sources and dedicated credential; retain workspace and images.", file=stream)
        print("  Full stack will stop; restart if previously running.", file=stream)
        print("  No downloads or persistent-data deletion.", file=stream)
    elif value.get("operation") in ("uninstall", "reinstall") and "desired" in value:
        print(value["operation"].upper() + " " + value["configuration"]["profile"], file=stream)
        print("  Installation state: " + value["configuration"].get("state", "installed") +
              " -> " + value["desired"]["state"], file=stream)
        print("  " + ("Stop project services and remove exact managed sources." if
              value["operation"] == "uninstall" else "Recreate exact managed sources from retained manifest."), file=stream)
        for key, name in sorted(value["configuration"]["volumes"].items()):
            print("  Retain " + key + ": " + name, file=stream)
        if value["configuration"].get("retained_workspace"):
            print("  Retain dormant workspace: " + value["configuration"]["retained_workspace"], file=stream)
        print("  Retain images, credentials, backups, manifest and existing Core network.", file=stream)
        print("  Leave stopped and inhibited; no downloads or persistent-data deletion.", file=stream)
    elif "configuration" in value:
        cfg=value["configuration"]
        print(value["operation"].upper(), cfg["profile"], cfg["mode"], file=stream)
        for key,image in cfg["images"].items():
            print("  "+key+": "+image, file=stream)
        for key,name in cfg["volumes"].items():
            print("  "+key+" volume: "+name, file=stream)
        if "units" in value:
            print("  units: "+", ".join(value["units"]), file=stream)
            print("  verify components: "+", ".join(value["verify_components"]), file=stream)
        print("  No downloads or persistent-data deletion.", file=stream)
    else:
        print(json.dumps(value,indent=2,sort_keys=True), file=stream)


def confirm(word):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise HostError("Interactive approval required")
    print("Type "+word+" to authorize the reviewed operation: ",end="",file=sys.stderr,flush=True)
    return input()==word


def secret_input():
    print("Administrator email: ",end="",file=sys.stderr,flush=True)
    return input().strip(),getpass.getpass("Administrator password: ")


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json",action="store_true")
    sub=p.add_subparsers(dest="operation",required=True)
    install=sub.add_parser("install")
    install.add_argument("--mode",required=True,choices=("cpu","nvidia"))
    install.add_argument("--without-execution",action="store_true")
    for component in c.MOUNTS:
        install.add_argument("--"+component+"-image")
    install.add_argument("--apply",action="store_true")
    for operation in ("start","stop","repair"):
        cmd=sub.add_parser(operation)
        cmd.add_argument("component",nargs="?",choices=tuple(c.MOUNTS))
        cmd.add_argument("--dry-run",action="store_true")
        if operation=="repair":
            cmd.add_argument("--apply",action="store_true")
    backup = sub.add_parser("backup")
    backup.add_argument("--include-models", action="store_true")
    backup.add_argument("--apply", action="store_true")
    restore = sub.add_parser("restore")
    restore.add_argument("backup")
    restore.add_argument("--apply", action="store_true")
    for operation in ("update", "rollback-image"):
        cmd = sub.add_parser(operation)
        cmd.add_argument("component", nargs="?" if operation=="update" else None, choices=tuple(c.MOUNTS))
        if operation == "update":
            cmd.add_argument("--image")
        cmd.add_argument("--apply", action="store_true")
    for operation in ("add", "remove"):
        cmd = sub.add_parser(operation)
        cmd.add_argument("component", choices=("execution",))
        if operation == "add":
            cmd.add_argument("--image")
        cmd.add_argument("--apply", action="store_true")
    for operation in ("uninstall", "reinstall"):
        cmd = sub.add_parser(operation)
        cmd.add_argument("--apply", action="store_true")
    provision = sub.add_parser("provision")
    provision.add_argument("component", nargs="?", choices=tuple(c.MOUNTS))
    provision.add_argument("--without-execution", action="store_true")
    provision.add_argument("--base-image")
    provision.add_argument("--python", action="append", default=[])
    provision.add_argument("--apt", action="append", default=[])
    provision.add_argument("--apply", action="store_true")
    custom = sub.add_parser("customize")
    custom.add_argument("component", choices=("execution",))
    custom.add_argument("--apt", action="append", default=[])
    custom.add_argument("--python", action="append", default=[])
    custom.add_argument("--apply", action="store_true")
    sub.add_parser("artifacts")
    sub.add_parser("status")
    sub.add_parser("doctor")
    return p


def main(argv=None, *, host=None):
    args=parser().parse_args(argv)
    host=Host() if host is None else host
    try:
        host.host_check()
        integrated = (args.operation == "customize" or
                      (args.operation in ("update","add") and args.image is None) or
                      (args.operation == "install" and not any(getattr(args,k+"_image") for k in c.MOUNTS)))
        if integrated:
            from lifecycle import operations
            result = operations.run(host,args.operation,component=getattr(args,"component",None),
                mode=getattr(args,"mode","cpu"),without_execution=getattr(args,"without_execution",False),
                apt=getattr(args,"apt",()),python=getattr(args,"python",()),apply=args.apply,
                ask=confirm,show=lambda v: show(v,args.json,sys.stderr if args.apply else None))
            if args.apply or result.get("outcome"):
                show(result,args.json)
            return 0
        if args.operation == "provision":
            from lifecycle import provision
            components = provision.select(args.component, args.without_execution)
            report = lambda value: show(value, args.json, sys.stderr if args.apply else None)
            if args.python or args.apt or args.base_image:
                if components != ("execution",) or not (args.python or args.apt) or not args.base_image:
                    raise HostError("Customization requires execution, --base-image and --python or --apt")
                from lifecycle import customize
                result = customize.customize(host, args.base_image, args.python,
                    apt_specs=args.apt, apply=args.apply, ask=confirm, show=report)
            else:
                result = provision.provision(host, components, apply=args.apply, ask=confirm, show=report)
            if args.apply:
                show(result, args.json)
            return 0
        if args.operation == "artifacts":
            from lifecycle import artifacts
            rows = artifacts.list_records(host.data, host.podman)
            for row in rows:
                try:
                    artifacts.read(host.data, row["image_id"], row["component"], host.podman)
                    row["local_verified"] = True
                except (OSError, ValueError, HostError, core_build.BuildError):
                    row["local_verified"] = False
            show({"artifacts": rows}, args.json)
            return 0
        if args.operation in ("backup", "restore"):
            from lifecycle import s2_data as data
            token = data.new_token()
            if args.operation == "backup":
                plan = data.backup_plan(host, "s2-backup-"+token, args.include_models)
                apply = data.apply_backup
            else:
                plan = data.restore_plan(host, args.backup, token)
                apply = data.apply_restore
            show(plan, args.json, sys.stderr if args.apply and args.json else None)
            if args.apply:
                show(apply(host, plan, confirm), args.json)
            return 0
        if args.operation in ("update", "rollback-image"):
            from lifecycle import s2_data as data, s2_images as images
            plan = images.image_plan(host, args.operation, args.component,
                                     getattr(args, "image", None), "s2-backup-"+data.new_token())
            show(plan, args.json, sys.stderr if args.apply and args.json else None)
            if args.apply:
                show(images.apply_image(host, plan, confirm), args.json)
            return 0
        if args.operation in ("add", "remove"):
            from lifecycle import s2_execution as execution
            plan = execution.transition_plan(host, args.operation, getattr(args, "image", None))
            show(plan, args.json, sys.stderr if args.apply and args.json else None)
            if args.apply:
                show(execution.apply_transition(host, plan, confirm), args.json)
            return 0
        if args.operation in ("uninstall", "reinstall"):
            from lifecycle import s2_detach as detach
            plan = detach.detach_plan(host, args.operation)
            show(plan, args.json, sys.stderr if args.apply and args.json else None)
            if args.apply:
                show(detach.apply_detach(host, plan, confirm), args.json)
            return 0
        if args.operation=="install":
            profile="core" if args.without_execution else "local"
            images={k:getattr(args,k+"_image") for k in c.MOUNTS if getattr(args,k+"_image") is not None}
            if os.path.lexists(host.manifest):
                value=host.read()
                if value.get("state") == "detached":
                    raise HostError("Retained installation exists; use reinstall")
                if (value["profile"],value["mode"],value["images"])!=(profile,args.mode,images):
                    raise HostError("Existing installation differs; no implicit update or adoption")
                host.effective(value)
                host.resources(value)
                show({"outcome":"already-installed","components":host.snapshot(value)},args.json)
                return 0
            value=c.fresh(profile,args.mode,images,secrets.token_hex(16))
            plan=install_plan(host,value)
            show(plan,args.json,sys.stderr if args.apply and args.json else None)
            if args.apply:
                show(apply_install(host,value,plan,confirm,secret_input),args.json)
            return 0
        if args.operation=="doctor" and not os.path.lexists(host.manifest):
            host.clean()
            show({"rootless":True,"selinux":"Enforcing","installation":"absent",
                  "scope":"No image, port, network or hardware clearance until install preview"},args.json)
            return 0
        if args.operation in ("status","doctor"):
            value=host.read()
            if value.get("state") == "detached":
                from lifecycle import s2_detach as detach
                result = detach.inspect_detached(host, value)
                if args.operation == "doctor":
                    host.images(value)
                    host.hardware(value["mode"])
                    result.update(rootless=True, selinux="Enforcing", runtime_validated=False)
                show(result, args.json)
                return 0
            host.effective(value)
            host.resources(value)
            from lifecycle.s2_data import permit_present
            result={"state":"installed","profile":value["profile"],
                    "images":value["images"],"previous":value.get("previous",dict.fromkeys(value["images"])),
                    "volumes":value["volumes"],"retained_workspace":value.get("retained_workspace"),
                    "startup_inhibited":not permit_present(host),"components":host.snapshot(value)}
            if args.operation=="doctor":
                host.images(value)
                host.hardware(value["mode"])
                result["rootless"]=True
                result["selinux"]="Enforcing"
            show(result,args.json)
            return 0
        plan=operation_plan(host,args.operation,args.component)
        preview = args.dry_run or (args.operation=="repair" and not args.apply)
        show(plan,args.json,sys.stderr if args.json and not preview else None)
        if preview:
            return 0
        if args.operation=="repair" and not confirm("REPAIR"):
            raise HostError("Repair not authorized")
        show(routine(host,plan),args.json)
        return 0
    except (HostError, c.ConfigError, core_build.BuildError, OSError, ValueError) as exc:
        print("S1 refused or failed: "+(str(exc) if isinstance(exc,(HostError,c.ConfigError)) else type(exc).__name__),
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("S1 interrupted; inspect status before retry.",file=sys.stderr)
        return 130


if __name__=="__main__":
    raise SystemExit(main())
