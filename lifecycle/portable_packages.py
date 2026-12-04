# SPDX-License-Identifier: GPL-3.0-only
"""Connect existing package machinery to a portable installation's real base."""
from lifecycle import portable_install as p, artifacts, package_operations as ops
from lifecycle import package_state, cache_inventory, candidate_qualification as qualify
from lifecycle import migration_registry as reg, candidate_review

Error=ops.Error


def artifact_base(root,image,podman):
    receipt=artifacts.read(root,image,"execution",podman)
    return {"image_id":image,"plan_sha256":receipt["plan"]["plan_sha256"],"platform":"linux/amd64"}


def image_base(root,value,image,podman):
    slot=value["package_slots"].get(image)
    if slot is None:
        return artifact_base(root,image,podman)
    cache=ops.cache_path()
    acquisition=cache_inventory.record(cache/slot/"acquisition.json")
    cache_inventory.checked_digest(acquisition["plan"])
    binding=package_state.portable_binding(acquisition["plan"].get("installation"))
    if binding["identity"]!=value["identity"]:
        raise Error("Package image belongs to another installation")
    base=artifact_base(root,binding["base"]["image_id"],podman)
    if base!=binding["base"]:
        raise Error("Package base differs from local artifact receipt")
    smoke=qualify.plan(slot,cache,podman,installation=binding)
    if smoke["candidate"]["image_id"]!=image:
        raise Error("Package slot image differs from selected image")
    return base


def binding(root,value,podman):
    return {"identity":value["identity"],
            "base":image_base(root,value,value["images"]["execution"],podman)}


def observe(root,config,query,podman):
    value=p.read_installation(root,config,podman)
    p.verify_loaded(config,value,query)
    state=p.snapshot(podman,query,value)
    observation={"installation":binding(root,value,podman),"deployment_state":state}
    package_state.mode(observation)
    base=observation["installation"]["base"]
    evidence={"local_execution_identity_matches":True,"components":{"execution":base}}
    return observation,evidence,value["images"]["execution"]


def plan(root,config,query,podman,slot):
    observed,_,_=observe(root,config,query,podman)
    return qualify.plan(slot,ops.cache_path(),podman,installation=observed["installation"])


def candidates(root,config,query,podman,legacy_root):
    observed,_,running=observe(root,config,query,podman)
    image=observed["installation"]["base"]["image_id"]
    return candidate_review.report(ops.cache_path(),legacy_root,observed,query,podman,
        base_review=lambda local:(image,ops.image_config(local,image)[0]),active_image=lambda _:running)


def activation(root,value,slot,podman):
    base=binding(root,value,podman)
    if slot=="base":
        return base["base"]["image_id"],None
    smoke=qualify.plan(slot,ops.cache_path(),podman,installation=base)
    return smoke["candidate"]["image_id"],smoke
