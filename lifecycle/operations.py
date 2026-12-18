# SPDX-License-Identifier: GPL-3.0-only
"""Integrated operator operations using the existing local lifecycle primitives."""
from contextlib import nullcontext
import os
import secrets

from lifecycle import artifacts, config as c, core_build, customize, provision
from lifecycle import s1, s2_data as data, s2_detach as detach, s2_execution as execution
from lifecycle import s2_images as images
from lifecycle.host import HostError


def package_request(apt, python):
    if apt:
        return {"apt": customize.apt_request(apt),
                **({"python": customize.request(python)} if python else {})}
    return customize.request(python)


def retained_customization(host, value):
    if "execution" not in value["images"]:
        return None
    record = artifacts.read(host.data, value["images"]["execution"], "execution", host.podman)
    plan = record["plan"]
    return plan if plan.get("operation") == customize.OPERATION else None


def exact_specs(plan):
    kinds = customize.selections(plan["request"])
    locks = {"python":plan["lock"]} if "ecosystem" in plan["request"] else plan["lock"]
    result = {}
    for kind, req in kinds.items():
        versions = {row["name"]:row["version"] for row in locks[kind]}
        sep = "=" if kind == "apt" else "=="
        result[kind] = [row["name"]+sep+versions[row["name"]] for row in req["packages"]]
    return result, locks


def source_scope(components, request=None):
    """Read the reviewed recipes before approval, even without local bases.

    Synthetic identities are only used for this source snapshot, never
    selected, inspected, acquired, constructed or deployed.
    """
    result = {}
    for component in components:
        refs = artifacts.base_references(component)
        facts = {ref: {"id":str(i+1)*64, "os":"linux", "arch":"amd64",
                       "repo_digests":[ref]} for i,ref in enumerate(refs)}
        def inspect(ref):
            if ref in facts:
                return facts[ref]
            for info in facts.values():
                if info["id"] == ref:
                    return info
            raise HostError("Unexpected reviewed base")
        plan, _, _ = provision.prepare(component, inspect)
        result[component] = plan
    if request is not None:
        result["customization"] = customize.source_inputs(request)
    return result


def run(host, operation, *, component=None, mode=None, without_execution=False,
        apt=(), python=(), apply=True, ask, show, secret_input=s1.secret_input,
        lock=core_build.lock_runtime):
    """One operation lock and one known-scope approval, no nested lock."""
    host.host_check()
    with (lock() if apply else nullcontext()):
        before = host.read() if os.path.lexists(host.manifest) else None
        prior = None
        request = None
        expected_locks = None
        observed = None
        preferred = {}
        environment = None
        if operation == "install":
            if before is not None:
                if (mode is not None and mode != before["mode"]) or (
                        without_execution and before["profile"] != "core"):
                    raise HostError("Requested profile or hardware differs from retained installation")
                if before.get("state") == "detached":
                    plan = detach.detach_plan(host, "reinstall")
                    show(plan)
                    if not apply:
                        return plan
                    return detach.apply_detach(host, plan, ask, lock=nullcontext)
                host.effective(before)
                host.resources(before)
                return {"outcome":"already-installed","components":host.snapshot(before)}
            host.clean()
            mode = mode or host.detect_mode()
            environment = host.check_install_environment(mode)
            components = provision.select(without_execution=without_execution)
        else:
            if before is None or before.get("state","installed") != "installed":
                raise HostError("An attached installation is required")
            host.images(before)
            host.hardware(before["mode"])
            observed = data.observed(host, before)
            if operation == "add":
                if component != "execution" or "execution" in before["images"]:
                    raise HostError("Execution must be absent before adding it")
                components = ("execution",)
            elif operation in ("update","customize"):
                if component is not None and component not in before["images"]:
                    raise HostError("Select an installed component")
                if operation == "customize" and component != "execution":
                    raise HostError("Only Execution supports customization")
                components = tuple(before["images"]) if component is None else (component,)
                preferred = {k:before["images"][k] for k in components}
                if "execution" in components:
                    prior = retained_customization(host, before)
                    if prior:
                        preferred["execution"] = prior["base"]["image_id"]
                    if operation == "update" and prior:
                        specs, expected_locks = exact_specs(prior)
                        apt, python = specs.get("apt",()), specs.get("python",())
                        request = package_request(apt,python)
                    elif operation == "customize":
                        request = package_request(apt,python) if (apt or python) else None
            else:
                raise HostError("Unsupported integrated operation")
        sources = source_scope(components, request)
        preview = provision.provision(host,components,apply=False,ask=ask,show=lambda _:None,
                                      preferred=preferred)
        plan = {"operation":operation,"component":component,"components":list(components),
                "profile":("core" if without_execution else "local") if before is None else before["profile"],
                "mode":mode if before is None else before["mode"],
                "provisioning":preview,"reviewed_sources":sources,"preflight":environment,
                "source_snapshot_note":"Synthetic base IDs in reviewed_sources are comparison-only, not deployable images",
                "customization":request,"previous_customization":prior["request"] if prior else None,
                "preserved_exact_locks":expected_locks,"deletes_data":False,
                "deployment_changes":True,"backup_before_switch":operation in ("update","customize")}
        apt_scope = request is not None and "apt" in customize.selections(request)
        if apt_scope:
            plan["apt_dependency_scope"] = (
                "Retained exact APT lock only; changed resolution refused" if expected_locks is not None
                else "Approval includes necessary signed APT additions from reviewed repositories; no base upgrades or replacements")
        show(plan)
        if not apply:
            return plan
        # No-op standard update requires no approval, acquisition or stop.
        if (operation == "update" and
                preview["reused_images"] == {k:preferred[k] for k in components}):
            return {"outcome":"up-to-date","operation":operation,"downloads":False,"deployment_changes":False}
        if not ask(operation.upper()):
            raise HostError("Operation not authorized")
        def unchanged():
            if source_scope(components, request) != sources:
                raise HostError("Reviewed software inputs changed; request the operation again")
            if before is None:
                if host.check_install_environment(mode) != environment:
                    raise HostError("Fresh-install host checks changed; review again")
            elif host.read() != before or data.observed(host,before) != observed:
                raise HostError("Installation changed during operation; review again")
        def report(details):
            nonlocal apt_resolution
            if details.get("operation") == "acquire-apt":
                apt_resolution = details["lock"]
            show(details)
        apt_resolution = None
        def authorized(word):
            unchanged()
            if word == "ACQUIRE-APT":
                if not apt_scope or apt_resolution is None:
                    raise HostError("Missing resolved APT scope")
                if expected_locks is not None:
                    if apt_resolution != expected_locks.get("apt"):
                        raise HostError("APT resolution differs from retained exact customization")
                    return True
                # Signed resolver additions are within the explicitly approved APT scope.
                return True
            if word not in ("PULL","ACQUIRE","BUILD","INSTALL","UPDATE","ADD-EXECUTION"):
                raise HostError("Unexpected approval scope")
            return True
        unchanged()
        if provision.provision(host,components,apply=False,ask=ask,show=lambda _:None,
                               preferred=preferred) != preview:
            raise HostError("Provisioning selection changed after approval")
        result = provision.provision(host,components,apply=True,ask=authorized,show=show,
                                     preferred=preferred,lock=nullcontext)
        if result.get("new_container_residue"):
            raise HostError("Provisioning left unverified container residue; inspect before deployment")
        selected = result["images"]
        if set(selected) != set(components):
            raise HostError("Provisioned component selection differs from approved scope")
        unchanged()
        if request is not None:
            result = customize.customize(host,selected["execution"],python,apt_specs=apt,
                                        apply=True,ask=authorized,show=report,lock=nullcontext,
                                        preferred=before["images"]["execution"],expected_locks=expected_locks)
            if result.get("new_container_residue"):
                raise HostError("Customization left unverified container residue; inspect before deployment")
            selected["execution"] = result["image_id"]
        unchanged()
        if operation == "install":
            value = c.upgrade(c.fresh(plan["profile"],mode,selected,secrets.token_hex(16)))
            reviewed = s1.install_plan(host,value)
            return s1.apply_install(host,value,reviewed,authorized,secret_input,lock=nullcontext)
        if operation == "add":
            reviewed = execution.transition_plan(host,"add",selected["execution"])
            show(reviewed)
            return execution.apply_transition(host,reviewed,authorized,lock=nullcontext)
        changed = {k:v for k,v in selected.items() if v != before["images"][k]}
        if not changed:
            return {"outcome":"up-to-date","operation":operation,"deployment_changes":False}
        keys = tuple(changed)
        reviewed = images.image_plan(host,"update",keys,changed,"s2-backup-"+data.new_token())
        show(reviewed)
        return images.apply_image(host,reviewed,authorized,lock=nullcontext)
