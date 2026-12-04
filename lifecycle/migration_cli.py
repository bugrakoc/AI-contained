# SPDX-License-Identifier: GPL-3.0-only
"""Explicitly approved, controlled-lineage CLI integration.

Preview is the default. Apply is opt-in, TTY-only, digest-bound and limited
to the previously reviewed local installation. No package acquisition,
portable deployment, automatic recovery or host policy change is authorized.
"""
from lifecycle import migration_diagnostics as diagnostic
import uuid
from lifecycle import migration_registry as reg, migration_host_preflight as preflight
from lifecycle import migration_host_coordinator as coord, migration_config as cfg
from lifecycle import build_evidence

Error=cfg.Error
canonical=cfg.core_build.canonical


def run(command,config,registry,historical,query,podman,system_query,*,apply,interactive,ask,show,
        lock=diagnostic.lock_runtime,identity=uuid.uuid4,
        proposal=preflight.proposal,observe_rollback=preflight.rollback_observation,
        host_class=coord.Host,migrate=coord.migrate,rollback=coord.rollback):
    if command not in ("migrate","rollback"):
        raise Error("Unknown migration operation")
    if apply and not interactive:
        raise Error("Interactive human approval required; no changes made")
    # All input paths are fixed by the CLI; no user-provided archive or unit
    # paths and no environment override to bypass the reviewed lineage.
    def artifact(plan):
        evidence=build_evidence.check(podman)
        if (evidence.get("local_reviewed_build_evidence_matches") is not True
                or {k:v["image_id"] for k,v in evidence["components"].items()}!=plan["candidate_images"]):
            raise Error("Candidate artifact evidence differs")
        return canonical(evidence)
    def factory(root,plan,context):
        return host_class(config,root,plan,context,query,podman,system_query,artifact)
    if command=="migrate":
        token=identity().hex
        def review():
            return proposal(config,registry,historical,token,query,podman,system_query)
        plan,context,report=review()
        if report.get("blockers"):
            raise Error("Migration preflight blocked")
        display=dict(report,apply_requested=apply,apply_allowed=False,
                     approval_phrase="MIGRATE "+plan["plan_sha256"],
                     effects=["Stop M2 and fence both roles","Archive all current writable data and verify fresh recovery volumes",
                              "Install reviewed M3 sources, start and validate M3",
                              "Retain models, original data and all historical evidence; no host policy changes"])
        if report.get("mode") in ("cpu","nvidia"):
            display["memory_advisory"]=diagnostic.memory_profile(report["mode"])
        show(display)
        if not apply:
            return 0
        phrase=display["approval_phrase"]
        if ask(phrase)!=phrase:
            raise Error("Migration not approved; no changes made")
        def recheck():
            fresh,ctx,report=review()
            if report.get("blockers"):
                raise Error("Migration recheck blocked")
            return fresh,ctx
        result=migrate(registry,plan,context,phrase,recheck,factory,lock=lock)
    else:
        # The outer digest binds live host observations in addition to the
        # coordinator's durable journal plan. Only the explicit matching
        # human approval can authorize translating it into the inner phrase.
        def review():
            inner=coord.rollback_plan(registry)
            observed=observe_rollback(config,registry,inner,query,podman,system_query)
            return reg.seal({"schema":1,"operation":"review-controlled-rollback",
                             "rollback":inner,"observed":observed})
        outer=review()
        phrase="ROLLBACK "+outer["plan_sha256"]
        show({"schema":1,"read_only":True,"apply_requested":apply,"apply_allowed":False,
              "review":outer,"approval_phrase":phrase,
              "effects":["Stop and fence deployment roles","Verify selected recovery data and publish reviewed prior sources",
                         "Start and validate M2; preserve all other data and evidence",
                         "If prior M2 write permission was granted, preserve its newer writes"]})
        if not apply:
            return 0
        if ask(phrase)!=phrase:
            raise Error("Rollback not approved; no changes made")
        inner=outer["rollback"]
        result=rollback(registry,inner,"ROLLBACK "+inner["plan_sha256"],
                        lambda current: current==inner and review()==outer,factory,lock=lock)
    show(result)
    return 0
