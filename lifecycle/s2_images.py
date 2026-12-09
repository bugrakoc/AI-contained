# SPDX-License-Identifier: GPL-3.0-only
"""Explicit local image maintenance; data recovery is a separate operation."""
import sys

from lifecycle import artifacts, config as c, core_build, s2_data as data
from lifecycle.host import HostError


def selection(value, operation, component, image=None):
    after = c.upgrade(value)
    if after["state"] != "installed" or component not in after["images"]:
        raise HostError("Select an installed component")
    current = after["images"][component]
    if operation == "rollback-image":
        if image is not None:
            raise HostError("Rollback uses the recorded previous image")
        image = after["previous"][component]
        if image is None:
            raise HostError("No previous image recorded for " + component)
    elif operation != "update":
        raise HostError("Unsupported image maintenance operation")
    if not isinstance(image, str) or not c.IMAGE.fullmatch(image) or image == current:
        raise HostError("Select a different full immutable image ID")
    after["images"][component] = image
    after["previous"][component] = current
    return c.validate(after)


def review_artifact(host, component, image):
    """Local controlled-build evidence plus unchanged reviewed runtime policy."""
    try:
        record = artifacts.read(host.data, image, component, host.podman)
    except FileNotFoundError:
        raise HostError("No local build receipt for " + component + " image " + image) from None
    except core_build.BuildError as exc:
        # Do not expose arbitrary receipt contents or underlying diagnostics.
        if str(exc) == "Artifact receipt component or image differs":
            raise HostError("Artifact receipt component or image differs: " + component) from None
        raise HostError("Local build receipt validation failed: " + component) from None
    plan = record["plan"]
    if "experimental" in plan:
        raise HostError("Experimental image is not eligible")
    if component == "execution" and plan.get("operation") == "offline-execution-customization":
        # artifacts.read already checks standard base, reviewed installer and inherited config.
        return plan["plan_sha256"]
    if component == "execution":
        inputs = plan.get("acquisition", {}).get("inputs")
        paths = ("execution/Containerfile", "execution/install.sh")
    else:
        inputs = plan.get("inputs")
        paths = tuple("core/"+name for name in (
            "Containerfile."+component, "Containerfile."+component+"-m2",
            *core_build.INPUTS[component]))
        if component == "inference" and not isinstance(plan.get("ollama_source"), dict):
            raise HostError("Inference requires the reviewed lean build")
    if not isinstance(inputs, dict) or any(
            inputs.get(path) != core_build.preview.digest((core_build.ROOT/path).read_bytes())
            for path in paths):
        raise HostError("Candidate runtime policy differs from reviewed sources")
    return plan["plan_sha256"]


def image_plan(host, operation, component, image, backup):
    host.host_check()
    before = host.read()
    multiple = isinstance(component, tuple)
    if multiple:
        if (operation != "update" or not component or len(set(component)) != len(component)
                or not isinstance(image, dict) or set(image) != set(component)):
            raise HostError("Invalid coordinated update selection")
        after = before
        for key in component:
            after = selection(after, operation, key, image[key])
    else:
        after = selection(before, operation, component, image)
    # Require both current and proposed immutable images locally. Do not
    # implicitly repair a missing active image or replace a rollback artifact.
    host.images(before)
    try:
        host.images(after)
    except (HostError, core_build.BuildError):
        raise HostError("Proposed local image could not be verified for " + (", ".join(component) if multiple else component)
                        + "; check immutable image ID and platform") from None
    host.hardware(before["mode"])
    def evidence(value):
        if multiple:
            return {k: review_artifact(host, k, value["images"][k]) for k in component}
        return review_artifact(host, component, value["images"][component])
    current = evidence(before)
    chosen = evidence(after)
    recovery = data.backup_plan(host, backup, False)
    if recovery["configuration"] != before:
        raise HostError("Configuration changed during image review")
    host.generator(c.render(after, host.config))
    return {"operation": operation, "component": component, "requested_image": image,
            "configuration": before, "desired": after,
            "current_build_plan": current, "selected_build_plan": chosen,
            "backup": recovery, "observed": recovery["observed"],
            "downloads": False, "deletes_data": False}


def apply_image(host, reviewed, ask, *, lock=core_build.lock_runtime):
    operation = reviewed["operation"]
    if operation not in ("update", "rollback-image"):
        raise HostError("Unsupported image maintenance operation")
    if ask(operation.upper()) is not True:
        raise HostError("Image maintenance not authorized")
    with lock():
        if image_plan(host, operation, reviewed["component"], reviewed["requested_image"],
                      reviewed["backup"]["backup"]) != reviewed:
            raise HostError("Image maintenance plan changed after approval")
        before, after = reviewed["configuration"], reviewed["desired"]
        backup = reviewed["backup"]["backup"]
        component = reviewed["component"]
        published = False
        try:
            data.freeze(host, before)
            data.create_archives(host, reviewed["backup"])
            data.quiescent(host, before)
            host.images(before)
            host.images(after)
            def evidence(value):
                if isinstance(component, tuple):
                    return {k: review_artifact(host, k, value["images"][k]) for k in component}
                return review_artifact(host, component, value["images"][component])
            if (evidence(before) != reviewed["current_build_plan"] or
                    evidence(after) != reviewed["selected_build_plan"]):
                raise HostError("Image evidence changed during backup")
            data.publish_same_profile(host, before, after)
            published = True
            state = data.resume(host, after, reviewed["observed"], changed=True)
        except BaseException:
            # Resume handles failed activation by stopping and inhibiting.
            # Reverse only a completely published, verified, quiescent state.
            # Never repair a mixed publication or start the old image here.
            if published:
                try:
                    data.quiescent(host, after)
                    data.publish_same_profile(host, after, before)
                    print("Original configuration restored; deployment stopped and inhibited. "
                          "Data was not reverted. Review compatibility before explicit start.",
                          file=sys.stderr)
                except BaseException:
                    print("Original configuration not confirmed restored; inspect the inhibited "
                          "deployment before retry.", file=sys.stderr)
            print("Image maintenance failed; inspect deployment state and backup "+backup+
                  ". No persistent data or images deleted.", file=sys.stderr)
            raise
    multiple = isinstance(component, tuple)
    return {"outcome": "passed", "operation": operation, "component": component,
            "image": ({k:after["images"][k] for k in component} if multiple else after["images"][component]),
            "previous": ({k:after["previous"][k] for k in component} if multiple else after["previous"][component]),
            "backup": backup, "state": state, "runtime_validated": state == "running",
            "persistent_data_deleted": False, "downloads": False}
