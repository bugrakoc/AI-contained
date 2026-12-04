# SPDX-License-Identifier: GPL-3.0-only
"""M3.4 APT v1 host operations; no activation authority."""
import json
import os
from pathlib import Path

from lifecycle import adoption_preview, core_build, execution_build as old, migration_diagnostics
from lifecycle import package_apt as apt, package_operations as common, package_review, package_state, preview
from lifecycle import cache_ownership as ownership

Error=core_build.BuildError
ROOT=preview.ROOT
HELPER="execution/package-apt-v1.py"
RECIPE=b"""ARG BASE_IMAGE
FROM \x24{BASE_IMAGE}
USER 0:0
COPY install.py /opt/ai-contained/package-apt-v1.py
RUN python -I /opt/ai-contained/package-apt-v1.py install
USER 1001:0
"""


def inputs():
    result=common.inputs()
    for path in ("lifecycle/package_apt.py","lifecycle/package_apt_operations.py",HELPER):
        result[path]=preview.digest((ROOT/path).read_bytes())
    result["apt_recipe"]=preview.digest(RECIPE)
    return result


def acquisition_plan(value,evidence,observed,source=inputs):
    state=package_state.mode(observed)
    apt.exact_rows(value)
    review=package_review.plan_report(value,evidence,inputs=source)
    return common.seal({"schema":1,"operation":"apt-acquisition-v1",
        "review":review,"transaction":observed["transaction"],"deployment_state":state,
        "acquisition":{"network":"pasta","pull":"never","archive_limit_bytes":apt.MAX_BYTES,
            "sources":["https://deb.debian.org/debian trixie main",
                       "https://deb.debian.org/debian trixie-updates main",
                       "https://deb.debian.org/debian-security trixie-security main"],
            "signed_index_required":True,"additions_only":True,
            "dependencies":"operator-supplied exact lock; verify simulation before download"},
        "activation_authorized":False})


def resolution_plan(value,evidence,observed,source=inputs):
    state=package_state.mode(observed)
    request=package_review.request(value)
    if request["ecosystem"]!="apt":
        raise Error("Metadata resolution currently supports APT only")
    for row in request["packages"]:
        name,version=row["name"],row["version"]
        if (not apt.NAME.fullmatch(name) or (version is not None and
                (not apt.VERSION.fullmatch(version) or version.endswith(("+","-"))
                 or version.count(":")>1))):
            raise Error("Unsupported APT resolution selection")
    image,digest=adoption_preview.REVIEWED["execution"]
    component=evidence.get("components",{}).get("execution",{})
    if (evidence.get("local_reviewed_build_evidence_matches") is not True or
            (component.get("image_id"),component.get("plan_sha256"),component.get("platform"))!=
            (image,digest,"linux/amd64")):
        raise Error("Reviewed Execution base evidence required")
    return common.seal({"schema":1,"operation":"apt-metadata-resolution-v1",
        "request":request,"base":{"image_id":image,"plan_sha256":digest,"platform":"linux/amd64"},
        "base_evidence_sha256":core_build.canonical(evidence),"inputs":source(),
        "transaction":observed["transaction"],"deployment_state":state,"network":"pasta","pull":"never",
        "sources":["https://deb.debian.org/debian trixie main",
                   "https://deb.debian.org/debian trixie-updates main",
                   "https://deb.debian.org/debian-security trixie-security main"],
        "signed_index_required":True,"package_archives_authorized":False,
        "build_authorized":False,"activation_authorized":False})


def resolve(root,review,ask,show,*,interactive,runner=common.execute,lock=migration_diagnostics.lock_runtime,
            cleanup=None,cleanup_scope=None):
    common.check_cleanup_binding(cleanup,cleanup_scope)
    if not interactive:
        raise Error("Interactive operator approval required")
    plan=review()
    common.approve(common.approval_plan(plan,cleanup_scope),"RESOLVE-APT",ask,show,interactive=interactive)
    with lock():
        if review()!=plan:
            raise Error("APT resolution plan changed after approval")
        common.private_root(root,create=True)
        operation=ownership.Operation(root,"apt-resolve",plan)
        with common.disposable(operation, cleanup, show):
            stage=operation.stage
            bundle=stage/"bundle"
            bundle.mkdir(mode=0o700)
            request_bytes=(json.dumps(plan["request"],sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
            (bundle/"request.json").write_bytes(request_bytes)
            source=stage/"resolve.py"
            data=(ROOT/HELPER).read_bytes()
            if preview.digest(data)!=plan["inputs"][HELPER]:
                raise Error("APT resolution helper changed")
            source.write_bytes(data)
            operation.run(runner,"run","--rm","--name",operation.record["container"],
                   "--pull=never","--network=pasta","--user=0:0",
                   "--cap-drop=all","--cap-add=CHOWN","--cap-add=DAC_OVERRIDE",
                   "--cap-add=FOWNER","--cap-add=SETUID","--cap-add=SETGID",
                   "--security-opt=no-new-privileges","--http-proxy=false",
                   "--memory=2g","--memory-swap=2g","--pids-limit=128",
                   "--volume",str(bundle)+":/bundle:rw,Z",
                   "--volume",str(source)+":/opt/ai-contained/apt-resolve-v1.py:ro,Z",
                   "--entrypoint","python",plan["base"]["image_id"],
                   "-I","/opt/ai-contained/apt-resolve-v1.py","resolve")
            if ({p.name for p in bundle.iterdir()}!={"request.json","review.json"}
                    or old.regular(bundle/"request.json",package_review.MAX_INPUT)!=request_bytes):
                raise Error("Unexpected APT resolution output")
            result=common.read_review(bundle/"review.json")
            requested,rows=package_review.parse_review(result)
            apt.exact_rows(result)
            if requested!=plan["request"] or review()!=plan:
                raise Error("APT resolution request or inputs changed")
            source.unlink()
            # The output is a proposal only. No acquisition receipt is published.
            old.write_json(stage/"resolution.json",{"schema":1,"plan":plan,"review":result})
            for path in (bundle/"request.json",bundle/"review.json"):
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
            common.fsync_dir(bundle)
            common.fsync_dir(stage)
            common.fsync_dir(root)
            operation.published()
            show({"resolution_complete":True,"review_file":str(bundle/"review.json"),
                  "review":result,"resolved_packages":len(rows),
                  "acquisition_authorized":False,"build_authorized":False,"activation_authorized":False})


def lock_bytes(plan):
    return (json.dumps(plan["review"]["lock"],sort_keys=True,separators=(",",":"))+"\n").encode("ascii")


def verify_bundle(bundle,plan):
    old.directory(bundle)
    if {p.name for p in bundle.iterdir()}!={"lock.json","debs"}:
        raise Error("Unexpected APT bundle layout")
    if old.regular(bundle/"lock.json",package_review.MAX_INPUT)!=lock_bytes(plan):
        raise Error("APT lock changed")
    return apt.verify_archives(bundle/"debs",plan["review"]["lock"])


def cached(root,plan):
    common.private_root(root)
    slot=common.slot_path(root,plan)
    old.private(slot)
    if {p.name for p in slot.iterdir()}-{"bundle","acquisition.json","build.json"}:
        raise Error("Unexpected APT slot contents")
    evidence=verify_bundle(slot/"bundle",plan)
    if common.read_receipt(slot/"acquisition.json")!={"schema":1,"plan":plan,"bundle":evidence}:
        raise Error("APT acquisition receipt differs from verified bundle")
    return slot,evidence


def build_plan(root,plan):
    _,evidence=cached(root,plan)
    return build_plan_from_evidence(plan,evidence)


def build_plan_from_evidence(plan,evidence):
    body={"schema":1,"operation":"offline-apt-derivative-v1","acquisition":plan,
          "bundle":evidence,"network":"none","pull":"never",
          "activation_authorized":False,"maintainer_scripts":"May execute as container root during offline build"}
    body["candidate"]="localhost/ai-contained-execution:apt-v1-"+core_build.canonical(body)[:24]
    return common.seal(body)


def helper(plan):
    data=(ROOT/HELPER).read_bytes()
    if preview.digest(data)!=plan["review"]["inputs"][HELPER]:
        raise Error("APT helper source changed")
    return data


def acquire(root,review,ask,show,*,interactive,runner=common.execute,lock=migration_diagnostics.lock_runtime,
            reuse=False,cleanup=None,cleanup_scope=None):
    common.check_cleanup_binding(cleanup,cleanup_scope)
    if not interactive:
        raise Error("Interactive operator approval required")
    plan=review()
    if reuse:
        from lifecycle import cache_reuse
        import sys
        with lock():
            if review()!=plan:
                raise Error("APT acquisition plan changed before cache lookup")
            hit=cache_reuse.existing(root,plan,sys.modules[__name__])
            if hit is not None:
                show(hit)
                return
    common.approve(common.approval_plan(plan,cleanup_scope),"ACQUIRE-APT",ask,show,interactive=interactive)
    with lock():
        if review()!=plan:
            raise Error("APT plan changed after approval")
        common.private_root(root,create=True)
        slot=common.slot_path(root,plan)
        if os.path.lexists(slot):
            raise Error("APT bundle exists; no overwrite")
        operation=ownership.Operation(root,"apt-acquire",plan)
        with common.disposable(operation, cleanup, show):
            stage=operation.stage
            bundle=stage/"bundle"
            bundle.mkdir(mode=0o700)
            (bundle/"debs").mkdir(mode=0o700)
            (bundle/"lock.json").write_bytes(lock_bytes(plan))
            # Helper is in a separate read-only mount. APT runs as mapped
            # container root only, with no host state or persistent volumes.
            source=stage/"acquire.py"
            source.write_bytes(helper(plan))
            operation.run(runner,"run","--rm","--name",operation.record["container"],
                   "--pull=never","--network=pasta","--user=0:0",
                   "--cap-drop=all","--cap-add=CHOWN","--cap-add=DAC_OVERRIDE",
                   "--cap-add=FOWNER","--cap-add=SETUID","--cap-add=SETGID",
                   "--security-opt=no-new-privileges","--http-proxy=false",
                   "--memory=2g","--memory-swap=2g","--pids-limit=128",
                   "--volume",str(bundle)+":/bundle:rw,Z",
                   "--volume",str(source)+":/opt/ai-contained/apt-acquire-v1.py:ro,Z",
                   "--entrypoint","python",plan["review"]["base"]["image_id"],
                   "-I","/opt/ai-contained/apt-acquire-v1.py","acquire")
            evidence=verify_bundle(bundle,plan)
            if review()!=plan or os.path.lexists(slot):
                raise Error("APT acquisition inputs changed; staging retained")
            source.unlink()
            old.write_json(stage/"acquisition.json",{"schema":1,"plan":plan,"bundle":evidence})
            for path in (bundle/"lock.json",*(bundle/"debs").iterdir()):
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
            for path in (bundle/"debs",bundle,stage):
                common.fsync_dir(path)
            stage.rename(slot)
            common.fsync_dir(root)
            operation.published()
            show({"acquisition_complete":True,"bundle":evidence,
                  "acquisition_plan_sha256":plan["plan_sha256"],"activation_authorized":False})


def build(root,review,ask,show,query,exists,*,interactive,runner=common.execute,
          lock=migration_diagnostics.lock_runtime,reuse=False,cleanup=None,cleanup_scope=None):
    common.check_cleanup_binding(cleanup,cleanup_scope)
    if not interactive:
        raise Error("Interactive operator approval required")
    acquisition=review()
    archive_policy=None
    if acquisition.get("archive_lifecycle")=="managed-v1":
        from lifecycle import cache_retention
        archive_policy=cache_retention.policy_from_scope(cleanup_scope)
    plan=build_plan(root,acquisition)
    hit=None
    if reuse:
        from lifecycle import cache_reuse
        import sys
        with lock():
            if review()!=acquisition:
                raise Error("APT plan changed before cache verification")
            hit=cache_reuse.verified(root,acquisition,sys.modules[__name__])
    common.approve(common.approval_plan(plan,cleanup_scope,hit),"BUILD-APT",ask,show,interactive=interactive)
    with lock():
        if review()!=acquisition or build_plan(root,acquisition)!=plan:
            raise Error("APT build inputs changed after approval")
        if reuse and cache_reuse.verified(root,acquisition,sys.modules[__name__])!=hit:
            raise Error("Verified APT cache changed after build approval")
        slot,_=cached(root,acquisition)
        if exists(plan["candidate"]) or os.path.lexists(slot/"build.json"):
            raise Error("APT candidate or receipt exists")
        base=acquisition["review"]["base"]["image_id"]
        config,_=common.image_config(query,base)
        operation=ownership.Operation(root,"apt-build",plan)
        with common.disposable(operation, cleanup, show):
            tmp=operation.stage
            stage=Path(tmp)/"context"
            stage.mkdir(mode=0o700)
            (stage/"install.py").write_bytes(helper(acquisition))
            (stage/"Containerfile").write_bytes(RECIPE)
            iid=Path(tmp)/"image-id"
            operation.run(runner,"build","--pull=never","--network=none","--http-proxy=false",
                   "--no-cache","--layers=false","--rm=true","--force-rm=true",
                   "--platform","linux/amd64","--memory=2g","--memory-swap=2g",
                   "--iidfile",str(iid),"--build-arg","BASE_IMAGE="+base,
                   "--volume",str(slot/"bundle")+":/bundle:ro,Z",
                   "--label","io.ai-contained.component=execution",
                   "--label","io.ai-contained.package-plan="+plan["plan_sha256"],
                   "--tag",plan["candidate"],"--file",str(stage/"Containerfile"),str(stage))
            image=preview.normalize_id(old.regular(iid,256).decode("ascii").strip())
            info=core_build.image_info(query,plan["candidate"])
            if (preview.normalize_id(info["id"]),info["os"],info["arch"])!=(image,"linux","amd64"):
                raise Error("APT candidate identity mismatch")
            if core_build.image_info(query,image)!=info:
                raise Error("APT immutable candidate identity mismatch")
            candidate,labels=common.image_config(query,image)
            if (candidate!=config or labels.get("io.ai-contained.component")!="execution"
                    or labels.get("io.ai-contained.package-plan")!=plan["plan_sha256"]
                    or labels.get(ownership.LABEL)!=operation.record["id"]):
                raise Error("APT candidate configuration changed")
            if (review()!=acquisition or build_plan(root,acquisition)!=plan
                    or common.image_config(query,base)[0]!=config):
                raise Error("APT build inputs changed during build")
            record={"schema":1,"kind":"local-package-build-record","plan":plan,"output_image_id":image,
                    "runtime_validated":False,"independent_attestation":False,"activation_authorized":False}
            if archive_policy is not None:
                record["archive_policy"]=archive_policy
            old.write_json(slot/"build.json",record)
            common.fsync_dir(slot)
            operation.published(image)
            show(record)
