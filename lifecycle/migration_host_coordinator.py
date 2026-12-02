# SPDX-License-Identifier: GPL-3.0-only
"""Integrated internal migration coordinator.

An independently implemented host preflight must supply the approved context
and recheck it under lock. No public CLI entry point yet. All production
operations go through the scoped storage, publication, policy and runtime
adapters; test fixtures can replace those adapters, not host commands.
"""
import os
from lifecycle import migration_diagnostics as diagnostic
from pathlib import Path
import uuid
from lifecycle import migration_registry as reg, migration_workflow as flow
from lifecycle import migration_config as cfg, migration_mapping as mapping
from lifecycle import migration_publication as pub, migration_host_policy as policy
from lifecycle import migration_host_storage as storage, migration_host_runtime as runtime
from lifecycle import migration_transaction as tx, migration_guard as guard
from lifecycle import migration_recovery as historical_recovery
from lifecycle import migration_volume_backup as vol, migration_quiescence as quiet
from lifecycle import migration_storage as storage_policy, migration_commands, migration_continue
from lifecycle import install_checks, preview

Error=cfg.Error
canonical=cfg.core_build.canonical
DATA_RECEIPT="recovery-data-verified.json"
WRITE_INTENT="legacy-write-intent.json"
CONTEXT="host-context.json"


def validate_context(plan,context):
    reg.validate_plan(plan)
    if (not isinstance(context,dict) or set(context)!={"schema","manifest","legacy_images","mode",
            "namespace","approved_ids","guard_baseline","artifact_evidence","secret_names"}
            or context["schema"]!=1 or context["mode"] not in ("cpu","nvidia")
            or canonical(context)!=plan["source_hashes"].get("host_context")):
        raise Error("Host context not bound to reviewed transaction")
    pub.validate_manifest(context["manifest"],plan)
    if (set(context["legacy_images"])!=set(plan["candidate_images"])
            or any(not reg.valid_digest(v) for v in context["legacy_images"].values())
            or not reg.valid_digest(context["namespace"])
            or not reg.valid_digest(context["artifact_evidence"])):
        raise Error("Incomplete host artifact or namespace evidence")
    ids=sorted(quiet.approved_ids(context["approved_ids"]))
    if ids!=context["approved_ids"]:
        raise Error("External approval inventory must be canonical")
    names=context["secret_names"]
    if not isinstance(names,list) or names!=sorted(set(names)) or set(names)!=set(mapping.adoption.SECRETS.values()):
        raise Error("Unexpected retained secret inventory")
    baseline=context["guard_baseline"]
    if baseline!={"kind":"existing"}:
        if (not isinstance(baseline,dict) or set(baseline)!={"kind","preview"}
                or baseline["kind"]!="initial" or baseline["preview"].get("blockers")!=[]
                or baseline["preview"].get("selector_absent") is not True):
            raise Error("Unexpected initial guard review")
    hashes={"namespace":context["namespace"],"legacy_images":canonical(context["legacy_images"]),
            "mode":canonical(context["mode"]),"external_approvals":canonical(ids)}
    if any(plan["source_hashes"].get(k)!=v for k,v in hashes.items()):
        raise Error("Host context identities differ from plan")
    return context


def make_plan(identity,predecessor,volumes,images,context):
    """Bind context to the existing registry schema. Not a preflight."""
    sources={"host_context":canonical(context),"configuration":context["manifest"]["plan_sha256"],
             "namespace":context["namespace"],"legacy_images":canonical(context["legacy_images"]),
             "mode":canonical(context["mode"]),"external_approvals":canonical(context["approved_ids"])}
    plan=reg.plan(identity,predecessor,volumes,images,sources)
    validate_context(plan,context)
    return plan


class Host:
    def __init__(self,config,root,plan,context,query,podman,system_query,artifact_check,
                 *,run=migration_commands.invoke):
        self.config=cfg.safe_dir(Path(config))
        self.root=cfg.safe_dir(Path(root),private=True)
        self.plan=reg.validate_plan(plan)
        self.context=validate_context(plan,context)
        if reg.read(self.root/CONTEXT)!=context:
            raise Error("Retained host context differs from approval")
        self.query=query
        self.podman=podman
        self.system_query=system_query
        self.artifact_check=artifact_check
        self.manifest=context["manifest"]
        self.mode=context["mode"]
        self.namespace=context["namespace"]
        self.ids=context["approved_ids"]
        self.legacy=context["legacy_images"]
        self.manager=policy.Manager(self.root,self.config,query,run=run)
        self.store=storage.Storage(self.root,plan,podman,self.stopped,self.namespace,run=run)
        self.effective=None
        self.report=None

    def identities(self,*,candidate=False):
        if (self.system_query("getenforce")!="Enforcing"
                or self.podman("info","--format","{{.Host.Security.Rootless}}")!="true"
                or vol.namespace_digest(self.podman)!=self.namespace):
            raise Error("Host isolation or namespace changed")
        if not set(self.context["secret_names"])<=quiet.names(self.podman("secret","ls","--format","{{.Name}}")):
            raise Error("Retained secret names changed")
        for image in self.legacy.values():
            if preview.normalize_id(self.podman("image","inspect","--format","{{.Id}}",image))!=image:
                raise Error("Prior immutable image missing")
        if candidate:
            for image in self.plan["candidate_images"].values():
                if preview.normalize_id(self.podman("image","inspect","--format","{{.Id}}",image))!=image:
                    raise Error("Candidate immutable image missing")
            if self.artifact_check(self.plan)!=self.context["artifact_evidence"]:
                raise Error("Candidate build evidence changed")
        if install_checks.hardware(self.system_query,self.mode)[1]:
            raise Error("Host hardware prerequisites not met")
        return True

    def stopped(self):
        if storage.stopped(self.config,self.query,self.podman,self.plan,self.ids) is not True:
            raise Error("Stopped deployment not verified")
        if vol.namespace_digest(self.podman)!=self.namespace:
            raise Error("Stopped namespace changed")
        return True

    def reviewed_exit_143(self):
        """Strict reconciliation of the one previously observed stop failure.

        Do not broaden quiescence to accept arbitrary failed units. Every
        other deployment unit, job and protected volume must be stopped.
        """
        if guard.verify(self.config) is not None:
            raise Error("Both roles must remain fenced")
        observed=quiet.check(self.query,self.podman,allow_stopped=self.ids)
        states=observed["unit_states"]
        unit=migration_continue.UNIT
        if (set(states)!=set(quiet.UNITS)
                or states[unit]!={"load":"loaded","active":"failed"}
                or any(states[u]["active"]!="inactive" for u in tx.OLD+tx.NEW if u!=unit)
                or observed["known_containers_present"] or observed["queued_units"]
                or any(observed["named_volume_consumer_counts"].values())
                or observed["quiescence_blockers"]!=["Deployment units not all inactive"]
                or not observed["retained_network_active"]):
            raise Error("Shutdown has blockers beyond reviewed legacy Execution exit")
        policy.guard.verify_loaded(self.config,self.query,(unit,))
        policy.stage.assert_loaded(self.config,unit,"legacy")
        if vol.namespace_digest(self.podman)!=self.namespace:
            raise Error("Namespace changed")
        storage.old_rollback.no_target_consumers(self.podman,storage.protected_names(self.podman,self.plan),self.ids)
        migration_continue.failure_state(self.query)
        return True

    def stop_both(self):
        try:
            return self.manager.stop_both(self.stopped)
        except Error as original:
            # Preserve the first stop failure if exact exit-143 reconciliation fails.
            try:
                if self.reviewed_exit_143() is not True:
                    raise Error("Reviewed legacy Execution exit not established")
                reg.write(self.root/("legacy-exit143-"+uuid.uuid4().hex+".json"),
                          {"schema":1,"transaction":reg.reference(self.plan),
                           "unit":migration_continue.UNIT,"status":migration_continue.failure_state(self.query),
                           "forward":tx.Journal(self.root,self.plan["plan_sha256"]).read()})
                self.manager.reset_reviewed_legacy_execution(self.reviewed_exit_143)
                return self.stopped()
            except Exception as reconciliation:
                diagnostic.note(original,"Stop reconciliation failed: "+diagnostic.detail(reconciliation))
                raise original from reconciliation

    def capture(self):
        path=self.root/pub.MANIFEST
        if os.path.lexists(path):
            if reg.read(path)!=self.manifest:
                raise Error("Captured configuration changed")
            return True
        return pub.capture(self.config,self.root,self.manifest,self.plan)

    def ensure_guards(self,*,recovery=False):
        baseline=self.context["guard_baseline"]
        if baseline["kind"]=="existing":
            guard.verify(self.config)
        else:
            reviewed=baseline["preview"]
            partial={"guards":reviewed}
            if not recovery:
                if storage_policy.guard_preview(self.config)!=reviewed:
                    raise Error("Initial guard review changed")
                self.manager.bootstrap(reviewed,lambda:pub.inspect(self.config)==self.manifest["before"])
            # An interrupted first guard installation can be completed
            # only with exact expected partial bytes and no new sources.
            if pub.inspect(self.config)!=self.manifest["before"]:
                # Once staged, guard installation must have completed.
                guard.verify(self.config)
            else:
                try:
                    guard.verify(self.config)
                except (Error,OSError):
                    historical_recovery.partial_guards(self.config,partial)
                    if any(self.query("show",u,"-p","LoadState","--value")!="not-found" for u in tx.NEW):
                        raise Error("Unexpected new unit during partial guard recovery")
                    historical_recovery.complete_guards(self.config,partial)
        self.manager.fence_existing()
        # Never reload foreign configuration, including during containment.
        # Recognize only the approved before/after bytes or the exact
        # recovery mapping selected by the durable forward journal.
        forward=tx.Journal(self.root,self.plan["plan_sha256"]).read()
        target=pub.rollback_files(self.manifest,self.plan,forward)
        allowed=(self.manifest["before"],self.manifest["after"],target)
        pub.classification(self.config,allowed,target)
        # A fully published guard tree is not proof that daemon-reload
        # completed before an interruption. Load and check actual assertions
        # before stopping anything, even when no guard file needed recovery.
        self.manager.command("daemon-reload")
        expected=pub.inspect(self.config)
        for unit in tx.OLD+tx.NEW:
            if expected[policy.source_path(unit)] is None:
                if (self.query("show",unit,"-p","LoadState","--value")!="not-found"
                        or self.query("show",unit,"-p","ActiveState","--value")!="inactive"):
                    raise Error("Unexpected absent unit during fencing")
                continue
            guard.verify_loaded(self.config,self.query,(unit,))
            policy.stage.assert_loaded(self.config,unit,"legacy" if unit in tx.OLD else "new")
        return guard.verify(self.config) is None

    def containment(self):
        # No automatic restoration or old-role startup. Before any host
        # mutation, an interrupted capture can leave old services running;
        # once fencing intent exists, complete only exact reviewed guards.
        state=tx.Journal(self.root,self.plan["plan_sha256"]).read()
        if len(state["completed"])<1 and not os.path.lexists(self.root/"rollback-journal.json"):
            return
        self.ensure_guards(recovery=True)
        return self.stop_both()

    def verify_policy(self,expected):
        self.manager.command("daemon-reload")
        self.effective=policy.verify(self.config,expected,self.query,check=self.stopped)
        if self.effective.get("passed") is not True:
            raise Error("Effective policy verification failed")
        return True

    def final_policy(self,expected):
        # Independently re-verify rather than trust a previous in-memory
        # boolean; no daemon reload here. Both roles still fenced.
        self.effective=policy.verify(self.config,expected,self.query,check=self.stopped)
        return self.effective.get("passed") is True

    def runtime(self,role,volumes,*,forward=None):
        images=self.plan["candidate_images"] if role=="new" else self.legacy
        self.report=runtime.validate(self.config,self.root,role,self.plan,volumes,images,
                                     self.query,self.podman,self.system_query,self.ids,self.mode,
                                     forward=forward)
        return self.report.get("passed") is True

    def forward(self,step):
        if step=="capture_configuration":
            self.identities(candidate=True)
            return self.capture()
        if step=="fence_legacy":
            return self.ensure_guards()
        if step=="stop_legacy":
            return self.stop_both()
        if step=="verify_quiescent":
            return self.stopped()
        if step=="backup_writable":
            return self.store.create_archives()
        if step=="verify_disposable_restore":
            return self.store.create_reserve()
        if step=="install_fenced_configuration":
            return pub.publish(self.config,self.root,self.plan,self.stopped)
        if step=="verify_effective_units":
            return self.verify_policy(self.manifest["after"])
        if step=="unfence_new":
            self.identities(candidate=True)
            if self.store.verify_before_unfence() is not True or self.final_policy(self.manifest["after"]) is not True:
                raise Error("Pre-start backup or policy verification failed")
            return self.manager.permit("new",self.stopped)
        if step=="start_new":
            if guard.verify(self.config)!="new" or pub.inspect(self.config)!=self.manifest["after"]:
                raise Error("New startup policy changed")
            self.identities(candidate=True)
            self.manager.command("start",tx.NEW[0])
            return True
        if step=="validate_new":
            return self.runtime("new",self.plan["source_volumes"])
        raise Error("Unknown forward step")

    def verified(self,step):
        if step=="capture_configuration":
            return reg.read(self.root/pub.MANIFEST)==self.manifest
        if step=="fence_legacy":
            return guard.verify(self.config) is None
        if step in ("stop_legacy","verify_quiescent"):
            return self.stopped()
        if step=="backup_writable":
            return self.store.backups.verify()
        if step=="verify_disposable_restore":
            return self.store.verify_before_unfence()
        if step=="install_fenced_configuration":
            return self.stopped() and pub.inspect(self.config)==self.manifest["after"]
        if step=="verify_effective_units":
            return self.final_policy(self.manifest["after"])
        if step=="unfence_new":
            return guard.verify(self.config)=="new"
        if step=="start_new":
            return (guard.verify(self.config)=="new" and
                    all(self.query("show",u,"-p","ActiveState","--value")=="active" for u in tx.NEW))
        if step=="validate_new":
            return self.report is not None and self.report.get("passed") is True
        raise Error("Unknown verification step")

    def recovery_identity(self,review):
        """Metadata identity, not a pristine-content claim after writes."""
        self.stopped()
        volumes=review["recovery_volumes"]
        records={}
        for key in vol.KEYS:
            name=volumes[key]
            path,probe=vol.path_for(self.podman,name)
            label=None
            if review["recovery_data"]=="verified-reserve":
                if name!=storage.reserve_names(self.plan)[key]:
                    raise Error("Unexpected recovery volume")
                label=self.podman("volume","inspect","--format",
                                 '{{index .Labels "'+vol.LABEL+'"}}',name)
                if label!=self.plan["plan_sha256"]:
                    raise Error("Recovery reserve label changed")
            records[key]={"name":name,"path":str(path),"device":probe["device"],"label":label}
        self.stopped()
        return reg.seal({"schema":1,"transaction":reg.reference(self.plan),
                         "recovery_data":review["recovery_data"],"volumes":volumes,
                         "namespace":self.namespace,"identities":records})

    def prior_data(self,review):
        receipt_path=self.root/DATA_RECEIPT
        intent_path=self.root/WRITE_INTENT
        observed=self.recovery_identity(review)
        if os.path.lexists(intent_path):
            # Prior legacy permission may have allowed database/workspace
            # writes even if start failed. Never verify pristine contents,
            # re-extract, or select a different data source at this point.
            receipt=reg.read(receipt_path)
            expected={"schema":1,"transaction":reg.reference(self.plan),
                      "recovery_sha256":receipt["plan_sha256"]}
            if reg.read(intent_path)!=expected or receipt!=observed:
                raise Error("Recovery identity changed after legacy write authorization")
            return True
        if review["recovery_data"]=="verified-reserve":
            if self.store.verify_reserve_only() is not True:
                raise Error("Rollback reserve not verified")
        else:
            # No new-role write intent exists. Keep current original data;
            # verify every completed archive receipt, if any, never restore.
            for key in vol.KEYS:
                path=self.root/"archives"/(key+".json")
                if os.path.lexists(path):
                    receipt=reg.read(path)
                    source,_=vol.path_for(self.podman,self.plan["source_volumes"][key])
                    result=vol.worker(self.store.commands,"verify",source,
                                      self.root/"archives"/(key+".tar"),receipt)
                    if result!={"inventory_sha256":receipt["inventory_sha256"]}:
                        raise Error("Completed original backup differs")
        if self.recovery_identity(review)!=observed:
            raise Error("Recovery volume identity changed")
        if os.path.lexists(receipt_path):
            if reg.read(receipt_path)!=observed:
                raise Error("Retained recovery data identity changed")
        else:
            reg.write(receipt_path,observed)
        return True

    def allow_prior(self,review,expected):
        self.identities()
        if self.prior_data(review) is not True or self.final_policy(expected) is not True:
            raise Error("Prior startup prerequisites not verified")
        receipt=reg.read(self.root/DATA_RECEIPT)
        marker={"schema":1,"transaction":reg.reference(self.plan),
                "recovery_sha256":receipt["plan_sha256"]}
        path=self.root/WRITE_INTENT
        if os.path.lexists(path):
            if reg.read(path)!=marker:
                raise Error("Legacy write authorization evidence changed")
        else:
            # This is a monotonic data-risk marker, before publishing permit.
            reg.write(path,marker)
        return self.manager.permit("legacy",self.stopped)

    def rollback_step(self,step,review):
        expected=pub.rollback_files(self.manifest,self.plan,review["forward"])
        if step=="fence_and_stop":
            self.capture()
            self.ensure_guards(recovery=True)
            return self.stop_both()
        if step=="verify_recovery_data":
            self.identities()
            return self.prior_data(review)
        if step=="restore_prior_configuration":
            return pub.publish(self.config,self.root,self.plan,self.stopped,forward=review["forward"])
        if step=="verify_effective_policy":
            return self.verify_policy(expected)
        if step=="permit_prior":
            return self.allow_prior(review,expected)
        if step=="start_prior":
            if guard.verify(self.config)!="legacy" or pub.inspect(self.config)!=expected:
                raise Error("Legacy startup policy changed")
            self.identities()
            self.manager.command("start",tx.OLD[0])
            return True
        if step=="validate_prior":
            return self.runtime("legacy",review["recovery_volumes"],forward=review["forward"])
        raise Error("Unknown rollback step")

    def rollback_verified(self,step,review):
        if step=="fence_and_stop":
            return self.stopped()
        if step=="verify_recovery_data":
            return self.prior_data(review)
        if step=="restore_prior_configuration":
            return self.stopped() and pub.inspect(self.config)==pub.rollback_files(self.manifest,self.plan,review["forward"])
        if step=="verify_effective_policy":
            return self.final_policy(pub.rollback_files(self.manifest,self.plan,review["forward"]))
        if step=="permit_prior":
            return guard.verify(self.config)=="legacy" and os.path.lexists(self.root/WRITE_INTENT)
        if step=="start_prior":
            return guard.verify(self.config)=="legacy" and all(
                self.query("show",u,"-p","ActiveState","--value")=="active" for u in quiet.ACTIVE_LEGACY)
        if step=="validate_prior":
            return self.report is not None and self.report.get("passed") is True
        raise Error("Unknown rollback verification")


def migrate(registry,plan,context,answer,recheck,host_factory,*,lock=cfg.core_build.lock_runtime):
    """One approved forward operation. No forward replay."""
    validate_context(plan,context)
    if answer!="MIGRATE "+plan["plan_sha256"]:
        raise Error("Migration not approved")
    with lock():
        if recheck()!=(plan,context):
            raise Error("Host preflight changed after approval")
        # Registry initialization is an approved local metadata mutation,
        # after recheck under the same lifecycle lock. Preview never creates it.
        if not os.path.lexists(registry.root):
            registry.initialize()
        root=registry.begin(plan,answer,plan["source_volumes"],host_context=context)
        ref=reg.reference(plan)
        host=host_factory(root,plan,context)
        journal=tx.Journal(root,plan["plan_sha256"])
        try:
            for step in tx.STEPS:
                def operation(s=step):
                    if host.forward(s) is not True:
                        raise Error("Forward operation failed: "+s)
                journal.advance(step,operation,lambda s=step:host.verified(s))
            step="publish_activated_receipt"
            return registry.finish(ref,"activated",plan["source_volumes"],host.report)
        except BaseException as error:
            diagnostic.note(error,"Transaction: "+ref["id"])
            diagnostic.contain(host,error,step)
            raise


def rollback_plan(registry):
    review=flow.rollback_plan(registry)
    root=registry.directory(review["transaction"])
    context=reg.read(root/CONTEXT)
    plan,_=registry.load(review["transaction"])
    validate_context(plan,context)
    marker=None
    if os.path.lexists(root/WRITE_INTENT):
        marker=reg.read(root/WRITE_INTENT)
        receipt=reg.read(root/DATA_RECEIPT)
        if (not isinstance(receipt,dict) or tx.digest_record(receipt)!=receipt.get("plan_sha256")
                or marker!={"schema":1,"transaction":review["transaction"],
                            "recovery_sha256":receipt["plan_sha256"]}
                or receipt.get("transaction")!=review["transaction"]
                or receipt.get("volumes")!=review["recovery_volumes"]
                or receipt.get("recovery_data")!=review["recovery_data"]):
            raise Error("Invalid prior legacy write authorization")
    # A completed permission step without the durable risk marker is
    # inconsistent even if a later retry archived that step.
    progress=review["rollback_progress"]
    checkpoints=[reg.read(p) for p in root.glob("rollback-checkpoint-*.json")]
    if progress is not None:
        checkpoints.append(progress)
    for checkpoint in checkpoints:
        if (checkpoint.get("transaction")!=review["transaction"]
                or checkpoint.get("forward")!=review["forward"]):
            raise Error("Rollback checkpoint lineage mismatch")
        if "permit_prior" in checkpoint["completed"] and marker is None:
            raise Error("Completed legacy permission lacks write-intent evidence")
    # Bind actual persisted rollback data risk to the displayed approval.
    return reg.seal(dict(review,legacy_write_intent=marker))


def restart_journal(journal):
    """Archive the previous rollback attempt; retry from fencing.

    The forward journal, data verification receipt and monotonic legacy
    write-intent are never reset. A crash before atomic replacement merely
    leaves another historical checkpoint; no new mutation is authorized.
    """
    old=journal.read()
    reg.write(journal.root/("rollback-checkpoint-"+uuid.uuid4().hex+".json"),old)
    reg.replace(journal.path,old,dict(old,completed=[],pending=None))
    return journal.read()


def rollback(registry,review,answer,recheck,host_factory,*,lock=cfg.core_build.lock_runtime):
    if (not isinstance(review,dict) or review.get("operation")!="rollback-supported-layout"
            or tx.digest_record(review)!=review.get("plan_sha256")
            or answer!="ROLLBACK "+review["plan_sha256"]):
        raise Error("Rollback not approved")
    with lock():
        if rollback_plan(registry)!=review or recheck(review) is not True:
            raise Error("Rollback plan or host prerequisites changed")
        ref=review["transaction"]
        root=registry.directory(ref)
        plan,forward=registry.load(ref)
        context=validate_context(plan,reg.read(root/CONTEXT))
        host=host_factory(root,plan,context)
        journal=reg.RollbackJournal(root,ref,forward)
        if review["rollback_progress"] is None:
            journal.initialize()
        else:
            restart_journal(journal)
        try:
            # Each operation starts from a fresh fenced recovery attempt.
            # Exact known state checks are in the host adapters. Even a
            # no-op must pass its independently checked postcondition.
            for step in reg.ROLLBACK_STEPS:
                done=False
                def operation(s=step):
                    nonlocal done
                    if host.rollback_step(s,review) is not True:
                        raise Error("Rollback operation failed: "+s)
                    done=True
                def observe(s=step):
                    if not done:
                        return "before"
                    return "after" if host.rollback_verified(s,review) is True else "unknown"
                journal.advance(step,observe,operation)
            step="publish_rolled_back_receipt"
            return registry.finish(ref,"rolled-back",review["recovery_volumes"],host.report)
        except BaseException as error:
            diagnostic.note(error,"Transaction: "+ref["id"])
            diagnostic.contain(host,error,step)
            raise
