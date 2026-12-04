#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in isolated native failed-candidate cleanup probe.

One uniquely tagged offline derivative of the existing reviewed base;
no RUN instruction, acquisition, production mount or activation.
The synthetic returned operation is never published. Subsequent
cleanup must be previewed and explicitly approved by the operator.
"""
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from lifecycle import adoption_preview, cache_ownership as own, migration_diagnostics
from lifecycle import package_operations as ops


def exists(ref):
    status=subprocess.run(("podman","--remote=false","image","exists",ref),
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,check=False,timeout=30).returncode
    if status not in (0,1):
        raise ops.Error("Image existence observation failed")
    return status==0


def main():
    if len(sys.argv)!=1 or os.getuid()==0 or not all(
            stream.isatty() for stream in (sys.stdin,sys.stdout,sys.stderr)):
        raise ops.Error("Use an ordinary rootless interactive terminal; no arguments")
    base=adoption_preview.REVIEWED["execution"][0]
    candidate="localhost/ai-contained-execution:pkg-v1-"+secrets.token_hex(12)
    body={"schema":1,"operation":"isolated-failed-candidate-probe",
          "base":base,"candidate":candidate,"network":"none","pull":"never",
          "recipe":"FROM reviewed base only; no RUN instruction",
          "acquisition":{"plan_sha256":secrets.token_hex(32)},
          "activation_authorized":False}
    plan=ops.seal(body)
    def show(value):
        print(json.dumps(value,indent=2,sort_keys=True),flush=True)
    ops.approve(plan,"CREATE-FAILED-CANDIDATE-PROBE",lambda _:input("Type exact approval phrase: "),show,interactive=True)
    cache=Path(tempfile.mkdtemp(prefix="ai-contained-failed-candidate-probe-")).resolve()
    env=dict(os.environ,XDG_CACHE_HOME=str(cache))
    root=cache/"ai-contained"/"packages-v1"
    prefix="XDG_CACHE_HOME="+shlex.quote(str(cache))+" "+shlex.quote(str(ROOT/"ai-contained"))
    print("Isolated probe cache:",cache,flush=True)
    print(prefix+" cache status",flush=True)
    print(prefix+" cache clean --dry-run",flush=True)
    print(prefix+" cache clean",flush=True)
    subprocess.run((str(ROOT/"ai-contained"),"cache","status"),env=env,check=True)
    with migration_diagnostics.lock_runtime():
        if not exists(base) or exists(candidate):
            raise ops.Error("Reviewed base unavailable or candidate collision")
        ops.private_root(root,create=True)
        operation=own.Operation(root,"python-build",plan)
        context=operation.stage/"context"
        context.mkdir(mode=0o700)
        recipe=context/"Containerfile"
        recipe.write_text("FROM "+base+"\n",encoding="ascii")
        iid=operation.stage/"image-id"
        operation.run(ops.execute,"build","--pull=never","--network=none",
                      "--http-proxy=false","--no-cache","--layers=false",
                      "--rm=true","--force-rm=true","--platform","linux/amd64",
                      "--memory=256m","--memory-swap=256m",
                      "--iidfile",str(iid),"--label","io.ai-contained.component=execution",
                      "--label","io.ai-contained.package-plan="+plan["plan_sha256"],
                      "--tag",candidate,"--file",str(recipe),str(context))
        image=iid.read_text(encoding="ascii").strip().removeprefix("sha256:")
        own.image_identity(operation.stage,image,sync=True)
        own.fsync_dir(operation.stage)
        if image==base or not exists(image) or not exists(candidate):
            raise ops.Error("Unexpected probe output identity")
        show({"probe_complete":True,"operation_id":operation.record["id"],
              "phase":"returned","candidate":candidate,"image_id":image,
              "activation_authorized":False,"cache":str(cache)})
        print("Synthetic post-build validation abort: no publication. Preview exact image removal first, then stage cleanup with a fresh approval.",flush=True)
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (OSError,ValueError,ops.Error,subprocess.SubprocessError,KeyboardInterrupt) as error:
        print("Probe incomplete: "+type(error).__name__+
              "; retain isolated resources for scoped inspection.",file=sys.stderr)
        raise SystemExit(1) from None
