# SPDX-License-Identifier: GPL-3.0-only
"""Explicitly approved failed candidate removal, never a global prune.

Only an exact private iidfile plus matching immutable output, sole tag,
operation and plan labels can establish ownership. The absence of any
consumer must be observed, and the engine must accept nonforced removal.
Intermediate builders without durable identity remain protected.
"""
import json
import os

from lifecycle import cache_ownership as own, core_build, execution_build as old
from lifecycle import adoption_preview, package_review

Error = core_build.BuildError
MAX_CONTAINERS = 1024
# Native Go struct uses ID, while ordinary JSON serializes it as Id.
FORMAT = ('{"id":{{json .ID}},"tags":{{json .RepoTags}},'
          '"digests":{{json .RepoDigests}},'
          '"labels":{{json .Config.Labels}}}')


def inspect(query, ref):
    raw = query("image", "inspect", "--format", FORMAT, ref)
    if len(raw) > 1024*1024:
        raise Error("Unexpected candidate inspection size")
    value = json.loads(raw, object_pairs_hook=package_review.unique_object)
    if not isinstance(value, dict) or set(value) != {"id","tags","digests","labels"}:
        raise Error("Unexpected candidate inspection")
    image = value["id"].removeprefix("sha256:")
    if not own.HASH.fullmatch(image):
        raise Error("Invalid candidate immutable identity")
    return dict(value,id=image)


def local_digests(candidate, digests):
    """Podman may synthesize a repository digest even for a local build.

    Permit no digest or exactly one SHA-256 manifest reference for the
    sole candidate's repository. This is not image identity or provenance;
    the full observed metadata remains bound to the cleanup approval.
    """
    if digests is None or digests == []:
        return True
    if not isinstance(digests, list) or len(digests) != 1 or not isinstance(digests[0], str):
        return False
    prefix = candidate.rsplit(":", 1)[0] + "@sha256:"
    return (digests[0].startswith(prefix)
            and own.HASH.fullmatch(digests[0][len(prefix):]) is not None)


def container_images(query):
    def ids():
        value = query("ps", "--all", "--external", "--no-trunc", "--format", "{{.ID}}").splitlines()
        if len(value)>MAX_CONTAINERS or len(set(value))!=len(value) or any(not own.HASH.fullmatch(v) for v in value):
            raise Error("Invalid container inventory")
        return sorted(value)
    before = ids()
    result = []
    for cid in before:
        raw = query("container","inspect","--format","{{.Image}}",cid).strip().removeprefix("sha256:")
        if not own.HASH.fullmatch(raw):
            raise Error("Unverifiable container or builder image")
        result.append([cid,raw])
    if ids()!=before:
        raise Error("Container inventory changed")
    return result


def retained_identity(stage):
    path=stage/"image-id"
    if not os.path.lexists(path):
        return None
    image=old.regular(path,256).decode("ascii").strip().removeprefix("sha256:")
    if not own.HASH.fullmatch(image):
        raise Error("Invalid retained image ID")
    own.image_identity(stage,image)
    return image


def action(root,row,query,exists):
    from lifecycle import cache_cleanup as clean, cache_inventory as inv
    if not row["kind"].endswith("-build") or row["phase"] == "published":
        return None,None
    if not exists("image",row["candidate"]):
        return None,None
    if (row["schema"] != 2 or row["observation"] != "identity-matches"
            or row["phase"] not in ("failed","returned","running")
            or row["phase"] == "running" and row["boot_id"] == own.boot_id()
            or row["stage_cleanup"] != "none"):
        return None,"Candidate runner or stage identity unresolved"
    stage = root / row["stage"]
    if os.path.lexists(root / row["slot"] / "build.json"):
        return None,"Completed or partial build receipt protected"
    image = retained_identity(stage)
    if image is None:
        return None,"Missing exact failed candidate image identity"
    # Preserve all reviewed base IDs and any published candidate receipt.
    if image in {v[0] for v in adoption_preview.REVIEWED.values()}:
        raise Error("Reviewed base image is protected")
    rows, blockers = own.records(root)
    if any(not b.startswith("Unresolved owned operation: ") for b in blockers):
        raise Error("Unverified journal prevents image cleanup")
    if any(r["phase"]=="published" and r["image_id"]==image for r in rows):
        raise Error("Published image is protected")
    # Check all retained slots, including pre-journal historical receipts.
    with os.scandir(root) as entries:
        for index,entry in enumerate(entries):
            if index>=inv.MAX_ENTRIES:
                raise Error("Cache inventory exceeds entry limit")
            if own.HASH.fullmatch(entry.name):
                receipt=inv.acquisition(root/entry.name)
                if receipt.get("image_id")==image:
                    raise Error("Retained build image is protected")
    observed = inspect(query,row["candidate"])
    if (observed != inspect(query,image) or observed["id"] != image
            or observed["tags"] != [row["candidate"]]
            or not local_digests(row["candidate"],observed["digests"])
            or not isinstance(observed["labels"],dict)
            or observed["labels"].get(own.LABEL)!=row["id"]
            or observed["labels"].get("io.ai-contained.package-plan")!=row["plan_sha256"]
            or observed["labels"].get("io.ai-contained.component")!="execution"):
        return None,"Candidate ownership, immutable identity or sole tag differs"
    consumers = container_images(query)
    if any(i==image for _,i in consumers):
        return None,"Candidate has a container or builder consumer"
    if inspect(query,image)!=observed or inspect(query,row["candidate"])!=observed:
        raise Error("Candidate changed during inspection")
    return {"action":"remove-failed-candidate","image_id":image,
            "candidate":row["candidate"],"image_inspection_sha256":core_build.canonical(observed),
            "container_inventory_sha256":core_build.canonical(consumers),
            "stage_snapshot":clean.tree(stage,row["stage_identity"])},None


def apply(root,row,expected,query,exists):
    current,_=action(root,row,query,exists)
    if current!=expected:
        raise Error("Failed candidate cleanup evidence changed")
    # Never force, never prune parents, never delete by a mutable tag.
    query("image","rm","--no-prune",current["image_id"])
    if exists("image",current["image_id"]) or exists("image",current["candidate"]):
        raise Error("Failed candidate removal not verified")
