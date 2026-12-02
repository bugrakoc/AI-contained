# SPDX-License-Identifier: GPL-3.0-only
"""Internal single-approval workflow for the generalized registry.

Adapters are deliberately injected, not wired to the historical host-specific
commands. They must establish actual live policy, verified backup and
effective configuration postconditions. This module has no host mutation
authority by itself. Test adapters exercise ordering and crash boundaries.
"""
import os
from lifecycle import migration_registry as reg

Error = reg.Error


def migrate(registry, reviewed, answer, recheck, adapter, *, lock):
    reviewed=reg.validate_plan(reviewed)
    if answer!="MIGRATE "+reviewed["plan_sha256"]:
        raise Error("Migration not approved")
    with lock():
        if recheck()!=reviewed:
            raise Error("Migration plan changed after approval")
        root=registry.begin(reviewed,answer,adapter.live_mapping())
        ref=reg.reference(reviewed)
        journal=reg.tx.Journal(root,ref["plan_sha256"])
        try:
            for step in reg.tx.STEPS:
                journal.advance(step,lambda s=step:adapter.perform(s),
                                lambda s=step:adapter.verified(s))
            return registry.finish(ref,"activated",adapter.live_mapping(),adapter.runtime())
        except BaseException:
            # Contain only after a transaction has been published. Adapter
            # must fence before stopping and preserve every data source.
            # No automatic permission for old deployment, no forward replay.
            adapter.contain()
            raise


def rollback_plan(registry):
    view=registry.inspect()
    if view is None or view["terminal"] is not None:
        raise Error("No current rollback-eligible transaction")
    ref=view["reference"]
    path=registry.directory(ref)/"rollback-journal.json"
    progress=None
    if os.path.lexists(path):
        progress=reg.RollbackJournal(registry.directory(ref),ref,view["journal"]).read()
    return reg.seal({"schema":1,"operation":"rollback-supported-layout",
                     "transaction":ref,"forward":view["journal"],"rollback_progress":progress,
                     "recovery_data":view["recovery_data"],
                     "recovery_volumes":reg.rollback_mapping(view["plan"],view["journal"]),
                     "activation_sha256":None if view["activation"] is None else view["activation"]["plan_sha256"]})


def rollback(registry,reviewed,answer,adapter,*,lock):
    if (not isinstance(reviewed,dict) or reviewed.get("operation")!="rollback-supported-layout"
            or reg.tx.digest_record(reviewed)!=reviewed.get("plan_sha256")
            or answer!="ROLLBACK "+reviewed["plan_sha256"]):
        raise Error("Rollback not approved")
    with lock():
        if rollback_plan(registry)!=reviewed:
            raise Error("Rollback plan changed after approval")
        ref=reviewed["transaction"]
        root=registry.directory(ref)
        journal=reg.RollbackJournal(root,ref,reviewed["forward"])
        if reviewed["rollback_progress"] is None:
            journal.initialize()
        try:
            for step in reg.ROLLBACK_STEPS[len(journal.read()["completed"]):]:
                journal.advance(step,lambda s=step:adapter.observe_rollback(s,reviewed),
                                lambda s=step:adapter.perform_rollback(s,reviewed))
            return registry.finish(ref,"rolled-back",adapter.live_mapping(),adapter.runtime())
        except BaseException:
            # The adapter's containment can change a previously observed
            # postcondition; subsequent recovery must explicitly re-observe.
            adapter.contain()
            raise
