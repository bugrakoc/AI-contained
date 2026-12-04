#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in M3.5 final native cache validation, using real CLI approvals.

Only XDG_CACHE_HOME is isolated; the existing stopped deployment supplies
the reviewed base and transaction evidence. No runner replacement, package
code execution, activation, prune, host policy change, or receipt rewriting.
The successful derivative images and isolated journal remain for review.
"""
import argparse
import configparser
import errno
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lifecycle import cache_diagnostics as diag, cache_inventory as inv
from lifecycle import cache_ownership as own, migration_diagnostics, package_operations as ops
from lifecycle import migration_quiescence as quiet
from lifecycle import build_evidence, execution_build as historical

CLI = str(ROOT / "ai-contained")
FIXTURES = {
    "cowsay": ("python", "6.1", "274b1e6fc1b966d53976333eb90ac94cb07a450a700b455af9fbdf882244b30a"),
    "humanize": ("python", "4.17.0", "02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98"),
    "tree": ("apt", "2.2.1-1", "123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5"),
}


def require(condition, message):
    if not condition:
        raise ops.Error(message)


def emit(label, value):
    print(label + ": " + json.dumps(value, sort_keys=True), flush=True)


def read_cli(env, *args):
    # Let the CLI's own error message reach the operator. Only its JSON
    # stdout is captured, never raw package runner output.
    result = subprocess.run((CLI, *args), env=env, text=True,
                            stdout=subprocess.PIPE, check=True, timeout=300)
    return json.loads(result.stdout)


def run_cli(env, *args, expect_failure=False):
    print("\n$ " + shlex.join((CLI, *args)), flush=True)
    # Keep the child's real interactive stdin. Merge stdout and stderr
    # on the SAME PTY: Python input/readline can emit its prompt on stderr.
    # This preserves terminal checks and the order of plan/prompt output.
    # Echo the exact generated phrase beside the prompt; never supply input.
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen((CLI, *args), env=env, stdout=slave, stderr=slave)
    finally:
        os.close(slave)
    pending = b""
    phrase = None
    try:
        while True:
            try:
                chunk = os.read(master, 8192)
            except OSError as error:
                if error.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                match = re.fullmatch(rb'\s*"approval_phrase": "([A-Z-]+(?: [0-9a-f]{64} [0-9a-f]{32})?)",?\s*', line)
                if match:
                    phrase = match.group(1)
            if phrase and b"Type the exact approval phrase:" in pending:
                sys.stdout.buffer.write(b"\nCopy this approval phrase:\n"+phrase+b"\nApproval: ")
                sys.stdout.buffer.flush()
                phrase = None
            pending = pending[-65536:]
    finally:
        os.close(master)
    code = process.wait()
    require((code != 0) if expect_failure else code == 0,
            "Unexpected CLI exit; inspect above and preserve isolated evidence")
    emit("CLI exit", code)


def copy_regular(source, target, limit, expected_digest=None):
    """Copy a bounded, owned regular file, never a symlink or hardlink."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as reader:
        before = os.fstat(reader.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid()
                and before.st_nlink == 1 and not before.st_mode & 0o022
                and 0 < before.st_size <= limit, "Unsafe historical evidence file")
        out = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        h = hashlib.sha256()
        total = 0
        with os.fdopen(out, "wb") as writer:
            while chunk := reader.read(1024*1024):
                total += len(chunk)
                require(total <= before.st_size, "Historical evidence grew while copying")
                h.update(chunk)
                writer.write(chunk)
            require(total == before.st_size, "Historical evidence size changed")
            after = os.fstat(reader.fileno())
            require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)
                    == (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),
                    "Historical evidence changed while copying")
            require(expected_digest is None or h.hexdigest()==expected_digest,
                    "Historical archive digest changed while copying")
        return total


def seed_historical(cache):
    """Copy only necessary verified base evidence into the private test cache.

    The real historical cache is read-only here. No symlinks, shared files,
    logs, source rewrites or verification bypasses.
    """
    def query(*args):
        return subprocess.check_output(("podman","--remote=false",*args),
                                       text=True,timeout=60).strip()
    with migration_diagnostics.lock_runtime():
        evidence = build_evidence.check(query)
        source = historical.cache_root(historical.cache_path()) / "verified"
        historical.private(source)
        bundle = source / "bundle"
        historical.directory(bundle)
        acquisition = historical.read_json(source / "acquisition.json")
        archives = acquisition["bundle"]["archives"]
        total_expected = acquisition["bundle"]["archive_bytes"]
        require(isinstance(archives,dict) and len(archives)<=4096
                and type(total_expected) is int and 0<total_expected<=historical.MAX_BYTES
                and total_expected==evidence["components"]["execution"]["verified_archive_bytes"]
                and len(archives)==evidence["components"]["execution"]["verified_archive_count"],
                "Unexpected historical archive evidence")
        target = cache / "ai-contained-execution-m3" / "verified"
        target.parent.mkdir(mode=0o700)
        target.mkdir(mode=0o700)
        (target/"bundle").mkdir(mode=0o700)
        for name in ("debs","wheels"):
            historical.directory(bundle/name)
            (target/"bundle"/name).mkdir(mode=0o700)
        for name in ("acquisition.json","build-record.json"):
            copy_regular(source/name,target/name,2*1024**2)
        for name in ("apt.lock","requirements.lock","acquire.sh","archives.sha256"):
            copy_regular(bundle/name,target/"bundle"/name,1024*1024)
        total=0
        for name,digest in sorted(archives.items()):
            require(historical.ARCHIVE.fullmatch(name) is not None
                    and own.HASH.fullmatch(digest) is not None,
                    "Unexpected historical archive identity")
            total+=copy_regular(bundle/name,target/"bundle"/name,
                                historical.MAX_BYTES-total,digest)
        require(total==total_expected and build_evidence.check(query)==evidence,
                "Historical evidence changed during snapshot")
    emit("Verified historical evidence copied",{"archives":len(archives),"bytes":total,
         "logs_copied":False,"source_modified":False})


def slot(status, digest):
    matches = [s for s in status["slots"] if s["id"] == digest]
    require(len(matches) == 1, "Expected exact slot unavailable")
    return matches[0]


def verified(status, digest, *, integrity="verified", built=False, size=None):
    s = slot(status, digest)
    require(s["bundle_integrity"] == integrity and
            s["build_record"] == ("verified" if built else "absent") and
            (size is None or s["archive_bytes"] == size), "Unexpected slot state")
    return s


def fixture(name):
    ecosystem, version, digest = FIXTURES[name]
    require(own.HASH.fullmatch(digest) is not None, "Invalid fixture digest: "+name)
    selection = {"name":name, "version":version}
    data = {"schema":1, "request":{"schema":1,"ecosystem":ecosystem,"packages":[selection]},
            "lock":[dict(selection,sha256=digest)]}
    from lifecycle import package_review
    package_review.parse_review(data)
    return data


def request_file(directory, name, filename=None, *, reuse=False):
    data = fixture(name)
    path = directory / (filename or name+".json")
    if reuse and os.path.lexists(path):
        require(ops.read_review(path)==data,"Existing reviewed fixture differs")
        return str(path)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(data,stream)
    return str(path)


def inspect_cowsay_wheel(root, digest):
    path = root / digest / "bundle/wheels/cowsay-6.1-py3-none-any.whl"
    with zipfile.ZipFile(path) as wheel:
        entry = wheel.getinfo("cowsay-6.1.dist-info/entry_points.txt")
        require(entry.file_size <= 4096, "Unexpected entry point metadata")
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(wheel.read(entry).decode("utf-8"))
        require(parser.has_option("console_scripts","cowsay"), "Expected negative fixture entry point absent")
    emit("Negative fixture metadata", {"console_scripts":True,"imported":False})


def podman_exists(image):
    result = subprocess.run(("podman","--remote=false","image","exists",image),
                            check=False, timeout=30)
    require(result.returncode in (0,1), "Image observation failed")
    return result.returncode == 0


def age_fixture(path, seconds):
    # Only called on the newly created isolated receipts/logs, under lock.
    info = path.lstat()
    content = inv.record(path)
    old_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    os.utime(path, ns=(info.st_atime_ns, time.time_ns()-seconds*10**9),
             follow_symlinks=False)
    after = path.lstat()
    require((info.st_dev,info.st_ino)==(after.st_dev,after.st_ino)
            and content==inv.record(path)
            and hashlib.sha256(path.read_bytes()).hexdigest()==old_hash,
            "Fixture changed beyond intended timestamp")
    emit("Aged isolated fixture", {"name":path.name,"bytes_sha256":old_hash,"age_seconds":seconds})


def continuation_checkpoint(root, status):
    """Validate the completed negative-test phases before continuing.
    No failed operation is resumed; only later independent tests run.
    """
    apt_slots=[r for r in status["slots"] if r["kind"]=="apt"]
    require(len(apt_slots)<=1 and len(status["slots"])==3+len(apt_slots)
            and len(status["operations"])==6+2*len(apt_slots)
            and not (status["blockers"] or status["unknown_entries"] or status["unverified_stages"])
            and status["verified_archive_bytes"]==(59392 if apt_slots else 0)
            and status["diagnostics"]["count"]==3
            and status["diagnostics"]["expired_count"]==0,
            "Unexpected continuation checkpoint")
    from lifecycle import cache_eviction
    phases=[]
    for item in status["slots"]:
        if item["kind"]=="apt":
            continue
        digest=item["id"]
        verified(status,digest,integrity="retired-verified-receipt",size=0)
        rec=inv.record(root/digest/"acquisition.json")
        plan=rec["plan"]
        require(plan["review"]["request"]==fixture("cowsay")["request"]
                and plan["review"]["lock"]==fixture("cowsay")["lock"],
                "Continuation negative fixture differs")
        owner, builds=cache_eviction.related(root,root/digest,"python")
        require(all(r["phase"]=="failed" and r["stage_cleanup"]=="done"
                    and not podman_exists(r["candidate"]) for r in builds),
                "Continuation failed-build state differs")
        intent=inv.record(root/digest/cache_eviction.INTENT)
        phases.append((plan.get("archive_reuse") is False,
                       "archive_predecessor" in plan,len(builds),intent["reason"]))
    require(set(phases)=={(False,False,2,"explicit-discard"),
                         (False,True,0,"explicit-discard"),
                         (True,False,1,"no-cache")},
            "Continuation retirement/retry evidence differs")
    emit("PASS existing negative-test checkpoint",{"retired_slots":3,
         "failed_builds":3,"diagnostic_records":3,"archive_bytes":0})
    if not apt_slots:
        return None
    digest=apt_slots[0]["id"]
    kept=verified(status,digest,built=True,size=59392)
    rec=inv.record(root/digest/"acquisition.json")
    plan=rec["plan"]
    require(plan["review"]["request"]==fixture("tree")["request"]
            and plan["review"]["lock"]==fixture("tree")["lock"]
            and plan.get("archive_lifecycle")=="managed-v1"
            and kept["archive_policy"]=={"keep":True,"max_age_days":1,"max_archive_bytes":65536}
            and podman_exists(kept["image_id"]),
            "Existing APT keep-cache checkpoint differs")
    rows=[r for r in status["operations"] if r["slot"]==digest]
    acquisitions=[r for r in rows if r["kind"]=="apt-acquire"]
    builds=[r for r in rows if r["kind"]=="apt-build"]
    require(len(acquisitions)==len(builds)==1 and acquisitions[0]["phase"]=="published"
            and acquisitions[0]["observation"]=="identity-matches"
            and acquisitions[0]["stage_identity"]==own.identity(root/digest)
            and acquisitions[0]["plan_sha256"]==digest
            and builds[0]["phase"]=="published" and builds[0]["stage_cleanup"]=="done"
            and builds[0]["observation"]=="stage-cleaned"
            and builds[0]["image_id"]==kept["image_id"]
            and builds[0]["candidate"]==kept["candidate"]
            and builds[0]["plan_sha256"]==kept["build_plan_sha256"],
            "APT ownership or build evidence differs")
    emit("PASS existing APT keep-cache checkpoint",kept)
    return plan


def main():
    require(os.getuid()!=0 and all(s.isatty() for s in (sys.stdin,sys.stdout,sys.stderr)),
            "Use an ordinary rootless interactive terminal")
    parser=argparse.ArgumentParser()
    parser.add_argument("stopped_container",nargs="?")
    parser.add_argument("--continue-from",type=Path,help="Existing isolated cache checkpoint after negative tests")
    args=parser.parse_args()
    for name in FIXTURES:
        fixture(name)
    approved = sorted(quiet.approved_ids([args.stopped_container] if args.stopped_container else []))
    allow = tuple(a for cid in approved for a in ("--allow-stopped-container",cid))
    print("Native final validation: isolated cache, normal CLI approvals for every mutation.\n"
          "Expected real offline build failures: cowsay console entry point rejected.\n"
          "Successful test candidates remain inactive; no image deletion or global prune.\n"
          "Keep any approved external container stopped throughout.\n"
          "The approved setup copies verified historical base evidence, not logs.\n"
          "Later, explicitly approve aging two isolated fixture timestamps (not receipt bytes).",flush=True)
    require(input("Type START-M35-FINAL-VALIDATION: ")=="START-M35-FINAL-VALIDATION",
            "Validation not approved")
    baseline_env = dict(os.environ)
    baseline = read_cli(baseline_env,"cache","status")
    require(not baseline["blockers"], "Normal cache has blockers")
    prior_images = {s["image_id"]:podman_exists(s["image_id"]) for s in baseline["slots"] if "image_id" in s}
    if args.continue_from is None:
        directory = Path(tempfile.mkdtemp(prefix="ai-contained-m35-final-")).resolve()
        cache = directory / "cache"
        cache.mkdir(mode=0o700)
    else:
        directory=args.continue_from
        require(directory.parent==Path("/tmp") and directory.resolve()==directory
                and re.fullmatch(r"ai-contained-m35-final-[a-z0-9_]{8}",directory.name),
                "Continuation requires an exact isolated directory")
        historical.private(directory)
        cache=directory/"cache"
        historical.private(cache)
        require(len(baseline["slots"])==5 and baseline["verified_archive_bytes"]==326822
                and all(r["build_record"]=="verified" for r in baseline["slots"])
                and baseline["diagnostics"]["count"]==2
                and all(prior_images.values()),
                "Normal cache differs from previously validated baseline")
    root = cache / "ai-contained/packages-v1"
    env = dict(baseline_env,XDG_CACHE_HOME=str(cache))
    print("Isolated validation directory:",directory,flush=True)
    print("Inspect with: XDG_CACHE_HOME="+shlex.quote(str(cache))+" "+shlex.quote(CLI)+" cache status",flush=True)
    kept_plan=None
    if args.continue_from is None:
        cow, human, tree = (request_file(directory,name) for name in ("cowsay","humanize","tree"))
    else:
        cow, human = (str(directory/(name+".json")) for name in ("cowsay","humanize"))
        for name,path in (("cowsay",cow),("humanize",human)):
            require(ops.read_review(Path(path))==fixture(name),"Existing fixture differs")
        kept_plan=continuation_checkpoint(root,read_cli(env,"cache","status"))
        tree=request_file(directory,"tree","tree-reviewed.json",reuse=True)
    # XDG_CACHE_HOME also selects historical Execution build evidence.
    # Verify the real base first, then copy only that evidence and let the
    # ordinary package planner independently revalidate the copy.
    normal_plan=read_cli(baseline_env,"packages","plan",cow)
    if args.continue_from is None:
        seed_historical(cache)
    isolated_plan=read_cli(env,"packages","plan",cow)
    require(normal_plan["review"]==isolated_plan["review"]
            and normal_plan["transaction"]==isolated_plan["transaction"]
            and isolated_plan["deployment_state"]=="stopped",
            "Isolated reviewed base or deployment differs")
    if args.continue_from is None:
        require(not read_cli(env,"cache","status")["slots"],"Isolated cache not empty")

    def status():
        s=read_cli(env,"cache","status")
        require(not (s["blockers"] or s["unknown_entries"] or s["unverified_stages"]),
                "Isolated cache inventory unresolved")
        return s

    def plan(path,*opts):
        p=read_cli(env,"packages","plan",path,*opts)
        require(p["deployment_state"]=="stopped" and p["activation_authorized"] is False,
                "Stopped reviewed deployment required")
        return p

    def acquire(path,*opts):
        p=plan(path,*opts)
        run_cli(env,"packages","acquire",path,*opts,*allow)
        verified(status(),p["plan_sha256"])
        return p

    def exact_hit(path):
        before=status()
        run_cli(env,"packages","acquire",path,*allow)
        require(status()==before,"Cache hit changed inventory")
        emit("PASS exact repeated acquisition",path)

    def fail_build(path,p,*opts):
        before=status()
        bp=read_cli(env,"packages","build-plan",path,*opts)
        require(bp["acquisition"]==p and not podman_exists(bp["candidate"]),
                "Unexpected preexisting build candidate or changed plan")
        run_cli(env,"packages","build",path,*opts,*allow,expect_failure=True)
        after=status()
        ids={r["id"] for r in before["operations"]}
        new=[r for r in after["operations"] if r["id"] not in ids]
        require(len(new)==1 and new[0]["kind"]=="python-build"
                and new[0]["phase"]=="failed" and new[0]["stage_cleanup"]=="done"
                and new[0]["plan_sha256"]==bp["plan_sha256"]
                and new[0]["slot"]==p["plan_sha256"]
                and not podman_exists(bp["candidate"]),
                "Failure did not reach known runner failure with complete stage cleanup")
        emit("PASS real failed build and cleanup",new[0]["id"])
        return after

    def clean_exact(digest,action,discard=False):
        args=("--discard-slot",digest) if discard else ()
        preview=read_cli(env,"cache","clean","--dry-run",*allow,*args)
        actions=preview["actions"]
        require(len(actions)==1 and actions[0]["action"]==action
                and actions[0]["intent"]["slot"]==digest
                and not preview["retained"] and not preview["blockers"]
                and not preview["image_deletion_authorized"]
                and not preview["persistent_data_deletion_authorized"],
                "Unexpected cleanup scope; no mutation attempted")
        emit("Reviewed cleanup preview",preview)
        run_cli(env,"cache","clean",*allow,*args)
        require(read_cli(env,"cache","clean","--dry-run")["cleanup_complete"],
                "Cleanup not complete")

    if args.continue_from is None:
        # 1. Real persistent failure + verified cache reuse + explicit retirement.
        p=acquire(cow)
        digest=p["plan_sha256"]
        inspect_cowsay_wheel(root,digest)
        first=fail_build(cow,p)
        verified(first,digest)
        exact_hit(cow)
        second=fail_build(cow,p)
        verified(second,digest)
        clean_exact(digest,"retire-archive-bundle",discard=True)
        verified(status(),digest,integrity="retired-verified-receipt",size=0)
        fresh=acquire(cow)
        require(fresh["plan_sha256"]!=digest and "archive_predecessor" in fresh,
                "Fresh acquisition generation not established")
        clean_exact(fresh["plan_sha256"],"retire-archive-bundle",discard=True)

        # 2. No-cache duplicate acquisition refusal and real failed-build retirement.
        p=acquire(cow,"--no-cache")
        require(p.get("archive_reuse") is False,"No-cache plan not bound")
        before=status()
        run_cli(env,"packages","acquire",cow,"--no-cache",*allow,expect_failure=True)
        require(status()==before,"Repeated no-cache acquire changed inventory")
        failed=fail_build(cow,p,"--no-cache")
        verified(failed,p["plan_sha256"],integrity="retired-verified-receipt",size=0)
        require(plan(cow,"--no-cache")["plan_sha256"]!=p["plan_sha256"],
                "No-cache fresh generation unavailable")

    # 3. APT standalone exact hit and explicit keep-cache overrides.
    if kept_plan is None:
        p=acquire(tree)
        exact_hit(tree)
        run_cli(env,"packages","build",tree,"--keep-cache","--cache-max-age","1",
                "--cache-max-size","65536",*allow)
    else:
        p=plan(tree)
        require(p==kept_plan,"Current APT plan differs from kept checkpoint")
    kept=verified(status(),p["plan_sha256"],built=True,size=59392)
    require(kept["archive_policy"]=={"keep":True,"max_age_days":1,"max_archive_bytes":65536},
            "Keep policy not recorded")
    require(podman_exists(kept["image_id"]),"Kept candidate missing")
    emit("PASS APT keep-cache",kept)

    # 4. Controlled time fixtures; no production timestamps or receipt bytes changed.
    print("\nThe next test changes ONLY the modification timestamps of the isolated APT acquisition receipt\n"
          "and one isolated diagnostic record to simulate expiry. The real cache is untouched.\n"
          "Type AGE-ISOLATED-FIXTURES to authorize this test, or press Enter to cancel.",flush=True)
    require(input("Type AGE-ISOLATED-FIXTURES: ")=="AGE-ISOLATED-FIXTURES",
            "Timestamp fixture not approved")
    with migration_diagnostics.lock_runtime():
        verified(inv.inventory(root,cache/"legacy"),p["plan_sha256"],built=True,size=59392)
        records=diag.records(root)
        require(len(records)==3,"Diagnostic count rotation not demonstrated")
        expired_path, expired_record, _=records[0]
        age_fixture(root/p["plan_sha256"]/"acquisition.json",2*86400)
        age_fixture(expired_path,31*86400)
    require(status()["diagnostics"]["expired_count"]==1,"Expired log not reported")
    clean_exact(p["plan_sha256"],"remove-archive-bundle")
    verified(status(),p["plan_sha256"],integrity="disposed-verified-receipt",built=True,size=0)

    # 5. Successful no-cache Python build, count and age rotation.
    p=acquire(human,"--no-cache")
    s=status()
    require(s["diagnostics"]["expired_count"]==0 and s["diagnostics"]["count"]==3
            and expired_record["operation_id"] not in {r["operation_id"] for r in s["diagnostics"]["records"]},
            "Expired diagnostic not rotated")
    run_cli(env,"packages","build",human,"--no-cache",*allow)
    final=status()
    out=verified(final,p["plan_sha256"],integrity="disposed-verified-receipt",built=True,size=0)
    require(podman_exists(out["image_id"]) and final["verified_archive_bytes"]==0
            and final["diagnostics"]["count"]==3
            and final["diagnostics"]["expired_count"]==0
            and final["diagnostics"]["raw_output_retained"] is False,
            "Final isolated retention state differs")
    require(read_cli(env,"cache","clean","--dry-run")["cleanup_complete"],
            "Final cleanup preview incomplete")
    normal=read_cli(baseline_env,"cache","status")
    require(normal==baseline and all(podman_exists(image)==present for image,present in prior_images.items()),
            "Normal cache or prior image presence changed")
    emit("Final isolated inventory",final)
    emit("Final normal inventory",normal)
    emit("PASS M3.5 final native batch",{"isolated_cache":str(cache),
         "normal_cache_unchanged_during_this_invocation":True,"prior_image_presence_unchanged":True,
         "activation_authorized":False,"successful_test_candidates":[kept["image_id"],out["image_id"]],
         "note":"Expected repeated failure is persistent policy rejection, not successful transient recovery."})
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, ops.Error,
            subprocess.SubprocessError, KeyboardInterrupt) as error:
        print("Validation stopped: "+str(error)+"; preserve isolated cache and send terminal output.",file=sys.stderr)
        raise SystemExit(1) from None
