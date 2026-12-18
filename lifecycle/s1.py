# SPDX-License-Identifier: GPL-3.0-only
"""AI-contained local lifecycle and operator interface."""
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


def show(value, as_json=False, stream=None, *, verbose=False):
    from datetime import datetime
    stream = sys.stdout if stream is None else stream
    if as_json or verbose:
        print(json.dumps(value,indent=2,sort_keys=True),file=stream)
        return
    def line(text):
        print(text,file=stream)
    if value.get("dry_run"):
        line("Read-only preview; no application, downloads or deployment changes.")
        if value.get("generator_validation"):
            line("  Generator validation deferred until application.")
    op = value.get("operation")
    outcome = value.get("outcome")
    if outcome:
        line("Result: "+outcome.replace("-"," "))
    elif op:
        line(op.replace("-"," ").capitalize())
    if "provisioning" in value:
        p = value["provisioning"]
        line("  Profile: "+value["profile"]+"; hardware: "+value["mode"])
        for key in value["components"]:
            line("  "+key+": "+("reuse local image" if key in p["reused_images"] else "acquire and build if needed"))
        if value.get("previous_customization") or value.get("customization"):
            from lifecycle import customize
            for label, field in (("Existing additions","previous_customization"),("Desired additions","customization")):
                req = value.get(field)
                specs = [] if not req else [kind+":"+r["name"]+("="+r["version"] if r["version"] else "")
                         for kind,group in customize.selections(req).items() for r in group["packages"]]
                line("  "+label+": "+(", ".join(specs) or "none (standard Execution)"))
        if value.get("apt_dependency_scope"):
            line("  "+value["apt_dependency_scope"]+".")
        if value["backup_before_switch"]:
            line("  If images change: back up data, stop stack, switch images, restore prior running state.")
            line("  Image rollback does not reverse application data migrations.")
        elif op=="add":
            line("  Retain existing data; stop stack and add Execution.")
        elif op=="install":
            line("  Create project volumes and administrator credentials, then start selected services.")
            line("  Host conflicts checked; final generated-unit verification before installation.")
        line("  No persistent data deletion.")
    elif op=="acquire-apt":
        line("  Resolved APT additions: "+", ".join(r["name"]+"="+r["version"] for r in value["lock"]))
    elif op in ("provision","acquire","build","built","customize-execution","temporary-inputs") and not outcome:
        if value.get("component"):
            line("  "+value["component"])
        if value.get("plans"):
            line("  Components: "+", ".join(p["component"] for p in value["plans"]))
        if value.get("temporary_inputs"):
            line("  Temporary inputs: "+value["temporary_inputs"])
        if value.get("retained_existing_entries"):
            line("  Existing staging entries retained: "+str(len(value["retained_existing_entries"])))
    elif "configuration" in value:
        cfg=value["configuration"]
        line("  Profile: "+cfg["profile"]+"; hardware: "+cfg["mode"])
        if "keys" in value:
            line("  Data: "+", ".join(value["keys"]))
        if "targets" in value:
            line("  Restore data into new volumes: "+", ".join(sorted(value["targets"])))
        if "desired" in value and op in ("update","rollback-image"):
            for key,image in value["desired"]["images"].items():
                if cfg["images"][key]!=image:
                    line("  "+key+": "+cfg["images"][key][:12]+" -> "+image[:12])
            line("  Backup before switch; image rollback does not reverse data migrations.")
        if op in ("backup","restore","remove","update","rollback-image","add"):
            line("  Full stack stops and resumes if previously running.")
        if op=="remove":
            line("  Remove Execution runtime and dedicated credential; retain workspace and images.")
        if op in ("uninstall","reinstall"):
            line("  Retain all volumes, images, backups and retained configuration; leave stopped.")
        if op=="install":
            line("  Create project volumes and credentials, then start selected services.")
        if "units" in value:
            line("  Services: "+", ".join(value["units"]))
        line("  No persistent data deletion.")
    if "backup" in value:
        backup=value["backup"]
        line("  Backup: "+(backup["backup"] if isinstance(backup,dict) else backup))
    if "backups" in value:
        if not value["backups"]:
            line("No compatible backups found.")
        for i,row in enumerate(value["backups"],1):
            date=datetime.fromtimestamp(row["created"]).astimezone().isoformat(timespec="minutes")
            line(f"  {i}. {row['backup']} | {date} | {row['bytes']/1024**2:.1f} MiB | "+", ".join(row["keys"]))
        line("  Archive integrity is verified before restore.")
    if "state" in value:
        line("State: "+value["state"])
    if "profile" in value and "provisioning" not in value:
        line("Profile: "+value["profile"])
    if "startup_inhibited" in value:
        line("Startup inhibited: "+("yes" if value["startup_inhibited"] else "no"))
    components=value.get("components",{})
    if isinstance(components,dict):
        for key,row in components.items():
            container=row.get("container") or {}
            line("  "+key+": "+row["unit"]+" / "+str(container.get("health","not running")))
    if value.get("rootless") is True:
        line("Rootless Podman: yes; SELinux: "+value.get("selinux","unknown"))
    if value.get("temporary_inputs_retained"):
        line("Temporary inputs retained: "+value["temporary_inputs_retained"])
    for warning in value.get("warnings",[]):
        line("Warning: "+warning)


def confirm(word):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise HostError("Interactive approval required")
    print(word.replace("-"," ").capitalize()+" — proceed? [y/N] ",end="",file=sys.stderr,flush=True)
    try:
        return input().strip().lower() in ("y","yes")
    except EOFError:
        return False


def secret_input():
    print("Administrator email: ",end="",file=sys.stderr,flush=True)
    return input().strip(),getpass.getpass("Administrator password: ")


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    def flags(target):
        for name in ("json","dry-run","verbose"):
            target.add_argument("--"+name,action="store_true",default=argparse.SUPPRESS)
    flags(p)
    sub=p.add_subparsers(dest="operation",required=True)
    def command(name,help):
        cmd=sub.add_parser(name,help=help)
        flags(cmd)
        return cmd
    install=command("install","Install or reattach retained installation")
    install.add_argument("--mode",choices=("cpu","nvidia"))
    install.add_argument("--without-execution",action="store_true")
    for op in ("start","stop","repair","update"):
        command(op,op.capitalize()+" all or one component").add_argument("component",nargs="?",choices=tuple(c.MOUNTS))
    command("rollback","Select previous local image").add_argument("component",choices=tuple(c.MOUNTS))
    for op in ("add","remove"):
        command(op,op.capitalize()+" optional Execution").add_argument("component",choices=("execution",))
    custom=command("customize","Replace desired Execution package additions; no packages selects standard")
    custom.add_argument("component",choices=("execution",))
    custom.add_argument("--apt",action="append",default=[])
    custom.add_argument("--python",action="append",default=[])
    command("backup","Back up installation data").add_argument("--include-models",action="store_true")
    command("restore","Restore compatible backup into new volumes").add_argument("backup",nargs="?")
    command("uninstall","Detach runtime; retain data")
    command("status","Show current state")
    command("doctor","Check local host and installation")
    return p


def status(host, doctor=False):
    from lifecycle import s2_detach as detach, s2_data as data
    if not os.path.lexists(host.manifest):
        if doctor:
            host.clean()
        return {"state":"absent","rootless":True,"selinux":"Enforcing"}
    value=host.read()
    if value.get("state")=="detached":
        result=detach.inspect_detached(host,value)
        if doctor:
            host.images(value)
            host.hardware(value["mode"])
    else:
        warnings=[]
        try:
            snapshot=host.snapshot(value)
        except (HostError,ValueError,OSError) as exc:
            if doctor:
                raise
            snapshot={}
            warnings.append("Component inspection failed: "+(str(exc) if isinstance(exc,HostError) else type(exc).__name__))
        result={"state":"installed","profile":value["profile"],"images":value["images"],
                "previous":value.get("previous",dict.fromkeys(value["images"])),
                "volumes":value["volumes"],"retained_workspace":value.get("retained_workspace"),
                "startup_inhibited":not data.permit_present(host),"components":snapshot}
        # Status should remain useful when an image or unit is missing.
        for check in (host.effective,host.resources):
            try:
                check(value)
            except (HostError,ValueError,OSError) as exc:
                if doctor:
                    raise
                warnings.append(str(exc) if isinstance(exc,HostError) else type(exc).__name__)
        if warnings:
            result["warnings"]=warnings
        if doctor:
            host.images(value)
            host.hardware(value["mode"])
    if doctor:
        result.update(rootless=True,selinux="Enforcing",runtime_validated=False)
    return result


def main(argv=None, *, host=None):
    args=parser().parse_args(argv)
    host=Host() if host is None else host
    dry=getattr(args,"dry_run",False)
    as_json=getattr(args,"json",False)
    verbose=getattr(args,"verbose",False)
    previous_preview=getattr(host,"preview_only",False)
    host.preview_only=dry
    def emit(value,stream=None):
        show(value,as_json,stream,verbose=verbose)
    def report(value):
        if not dry:
            emit(value,sys.stderr)
    try:
        host.host_check()
        op=args.operation
        if op in ("install","update","add","customize"):
            from lifecycle import operations
            result=operations.run(host,op,component=getattr(args,"component",None),
                mode=getattr(args,"mode",None),without_execution=getattr(args,"without_execution",False),
                apt=getattr(args,"apt",()),python=getattr(args,"python",()),apply=not dry,
                ask=confirm,show=report)
        elif op in ("status","doctor"):
            result=status(host,op=="doctor")
        elif op in ("backup","restore"):
            from lifecycle import s2_data as data
            token=data.new_token()
            if op=="backup":
                plan=data.backup_plan(host,"s2-backup-"+token,args.include_models)
                apply=data.apply_backup
            else:
                name=args.backup
                if name is None:
                    rows=data.backup_choices(host)
                    if dry:
                        emit({"operation":"restore","backups":rows,"dry_run":True})
                        return 0
                    if not rows:
                        raise HostError("No compatible backups")
                    if not sys.stdin.isatty() or not sys.stderr.isatty():
                        raise HostError("Interactive backup selection required; specify a backup ID")
                    show({"operation":"restore","backups":rows},False,sys.stderr)
                    print("Select backup number (Enter cancels): ",end="",file=sys.stderr,flush=True)
                    try:
                        choice=int(input())
                    except (EOFError,ValueError):
                        raise HostError("Restore selection canceled") from None
                    if not 1<=choice<=len(rows):
                        raise HostError("Invalid backup selection")
                    name=rows[choice-1]["backup"]
                plan=data.restore_plan(host,name,token)
                apply=data.apply_restore
            report(plan)
            result=plan if dry else apply(host,plan,confirm)
        elif op=="rollback":
            from lifecycle import s2_data as data, s2_images as images
            plan=images.image_plan(host,"rollback-image",args.component,None,"s2-backup-"+data.new_token())
            report(plan)
            result=plan if dry else images.apply_image(host,plan,confirm)
        elif op=="remove":
            from lifecycle import s2_execution as execution
            plan=execution.transition_plan(host,op)
            report(plan)
            result=plan if dry else execution.apply_transition(host,plan,confirm)
        elif op=="uninstall":
            from lifecycle import s2_detach as detach
            plan=detach.detach_plan(host,op)
            report(plan)
            result=plan if dry else detach.apply_detach(host,plan,confirm)
        else:
            plan=operation_plan(host,op,args.component)
            report(plan)
            if dry:
                result=plan
            else:
                if op=="repair" and not confirm("REPAIR"):
                    raise HostError("Repair not authorized")
                result=routine(host,plan)
        if dry:
            result=dict(result,dry_run=True,generator_validation="deferred; no temporary files created")
        emit(result)
        return 0
    except (HostError,c.ConfigError,core_build.BuildError,OSError,ValueError,EOFError) as exc:
        message=str(exc) if isinstance(exc,(HostError,c.ConfigError,core_build.BuildError)) else type(exc).__name__
        if as_json:
            print(json.dumps({"outcome":"failed","error":message}),file=sys.stdout)
        else:
            print("AI-contained refused or failed: "+message,file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("AI-contained interrupted; inspect status before retry.",file=sys.stderr)
        return 130
    finally:
        host.preview_only=previous_preview


if __name__=="__main__":
    raise SystemExit(main())
