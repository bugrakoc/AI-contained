# SPDX-License-Identifier: GPL-3.0-only
"""Effective policy verification and scoped user-manager operations.

Internal adapters only. The caller must hold the lifecycle lock, bind the
exact approved configuration and host observations to durable intent, and
prove quiescence. No global services, enablement, sudo or policy mutation.
"""
import os
import re
from lifecycle import migration_diagnostics as diagnostic
from pathlib import Path
import subprocess
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_stage as stage, migration_switchback as switchback
from lifecycle import migration_publication as publication, migration_transaction as tx
from lifecycle import migration_commands, migration_quiescence as quiet, migration_storage
from lifecycle import adoption_checks

Error=cfg.Error
GENERATED={u for u in tx.OLD if u.endswith(".service") and not u.endswith("-ipc.service")} | stage.GENERATED | {tx.KEEP}
UNITS=tx.OLD+tx.NEW+(tx.KEEP,)
PROPERTIES=("Wants","Requires","After","PartOf","WantedBy","RequiredBy","Triggers","TriggeredBy","BindsTo","Conflicts")


def source_path(unit):
    if unit not in UNITS:
        raise Error("Unreviewed unit")
    if unit==tx.KEEP:
        return "containers/systemd/ai-contained-m1.network"
    if unit in GENERATED:
        return "containers/systemd/"+unit.removesuffix(".service")+".container"
    return "systemd/user/"+unit


# Reverse Requires/BindsTo/PartOf and explicit stop propagation can
# transitively stop units outside the named systemctl stop arguments.
STOP_RELATIONS=("RequiredBy","BoundBy","ConsistsOf","PropagatesStopTo")


def stop_scope(unit,query):
    if unit not in tx.OLD+tx.NEW:
        raise Error("Unreviewed stop dependency query")
    allowed=set(tx.OLD if unit in tx.OLD else tx.NEW)
    result={prop:sorted(set(query("show",unit,"-p",prop,"--value").split()))
            for prop in STOP_RELATIONS}
    if any(set(names)-allowed for names in result.values()):
        raise Error("Stop propagation outside approved deployment role: "+unit)
    return result


def dependency_policy(unit,query,present):
    props={p:set(query("show",unit,"-p",p,"--value").split()) for p in PROPERTIES}
    if props["Triggers"] or props["TriggeredBy"]:
        raise Error("Unexpected trigger dependency: "+unit)
    role=set(tx.OLD) if unit in tx.OLD else set(tx.NEW) if unit in tx.NEW else set(UNITS)
    if any(props[p] & (set(tx.OLD+tx.NEW)-role) for p in ("Wants","Requires","PartOf","BindsTo")):
        raise Error("Cross-role startup dependency: "+unit)
    if (props["WantedBy"]|props["RequiredBy"])-role:
        raise Error("Unexpected reverse startup dependency: "+unit)
    if (props["Wants"]|props["Requires"]|props["PartOf"]|props["BindsTo"]) & (set(UNITS)-present):
        raise Error("Dependency on absent project unit: "+unit)
    if unit=="ai-contained-m2.target" and not quiet.ACTIVE_LEGACY-{unit} <= props["Wants"]:
        raise Error("Legacy target dependency missing")
    if unit in tx.NEW:
        stage.verify_dependencies(unit,query)
    result={p:sorted(v) for p,v in props.items()}
    if unit!=tx.KEEP:
        result.update(stop_scope(unit,query))
    return result


def native_verify(paths):
    result=subprocess.run(("systemd-analyze","--user","verify","--man=no","--generators=no",*paths),
                          capture_output=True,text=True,timeout=60,check=False,stdin=subprocess.DEVNULL)
    if result.returncode or result.stderr.strip():
        raise Error("Effective systemd verification reported errors or warnings")
    return True


def observe(config,expected,query,*,runtime=None,assert_check=stage.assert_loaded,
            allow_inactive_network=False):
    """Verify all present sources, loaded assertions, drop-ins and dependencies.

    The independently regenerated comparison is done separately by verify().
    Absent staged units must actually be absent, not merely inactive.
    """
    if set(expected)!=publication.PATHS or publication.inspect(config)!=expected:
        raise Error("Configuration differs from reviewed publication")
    if guard.verify(config) is not None:
        raise Error("Both roles must remain fenced")
    runtime=Path(os.environ["XDG_RUNTIME_DIR"]) if runtime is None else Path(runtime)
    if not runtime.is_absolute():
        raise Error("Invalid runtime directory")
    present={u for u in UNITS if expected[source_path(u)] is not None}
    records={}
    fragments={}
    for unit in UNITS:
        load=query("show",unit,"-p","LoadState","--value")
        active=query("show",unit,"-p","ActiveState","--value")
        if unit not in present:
            # A guard drop-in by itself can cause a metadata-only loaded
            # unit on some managers. Refuse that unsupported state instead
            # of guessing at whether it is startable.
            if load!="not-found" or active!="inactive":
                raise Error("Unexpected absent unit state: "+unit)
            continue
        wanted = ({"active", "inactive"} if allow_inactive_network else {"active"}) if unit == tx.KEEP else {"inactive"}
        if load!="loaded" or active not in wanted:
            raise Error("Unexpected fenced unit state: "+unit)
        fragment=Path(query("show",unit,"-p","FragmentPath","--value"))
        source=query("show",unit,"-p","SourcePath","--value") or str(fragment)
        rel=source_path(unit)
        if source!=str(config/rel) or query("show",unit,"-p","NeedDaemonReload","--value")!="no":
            raise Error("Effective source or reload mismatch: "+unit)
        dropins=query("show",unit,"-p","DropInPaths","--value").split()
        if unit!=tx.KEEP:
            own=str(guard.guard_path(config,unit))
            if dropins.count(own)!=1:
                raise Error("Effective guard missing or duplicated: "+unit)
            dropins.remove(own)
            if assert_check(config,unit,"legacy" if unit in tx.OLD else "new") is not True:
                raise Error("Loaded startup assertion not confirmed: "+unit)
        if any(not item["reviewed_policy_matches"] for item in adoption_checks.dropin_summary(" ".join(dropins))):
            raise Error("Unexpected effective drop-in: "+unit)
        if query("show",unit,"-p","UnitFileState","--value") not in ("static","generated"):
            raise Error("Unexpected unit enablement: "+unit)
        data,_=cfg.read_file(fragment)
        if unit in GENERATED:
            if fragment not in {runtime/"systemd"/d/unit for d in ("generator","generator.early","generator.late")}:
                raise Error("Generated fragment outside user runtime: "+unit)
            fragments[unit]=stage.normalized(data.decode("utf-8"))
        elif fragment!=config/rel or data!=publication.unpack(expected[rel])[0]:
            raise Error("Native unit differs from approved bytes: "+unit)
        records[unit]={"fragment":str(fragment),"sha256":cfg.preview.digest(data),
                       "dependencies":dependency_policy(unit,query,present),
                       "vendor_dropins":adoption_checks.dropin_summary(" ".join(dropins)),
                       "startup_assertion_verified":unit!=tx.KEEP}
    if publication.inspect(config)!=expected or guard.verify(config) is not None:
        raise Error("Source policy or fence changed during observation")
    return records,fragments


def normalize_legacy_webui(unit,text):
    """Only the observed initial option permutations of the inactive M1 UI.

    Keep the existing historical normalizer and receipts unchanged. This
    supplemental comparison is scoped to this unit and exact run prefix.
    Do not tokenize/requote systemd command lines or sort the full argv.
    """
    if unit!="ai-contained-m1-webui.service":
        return text
    def line_normalized(line):
        match=re.fullmatch(
            r'(ExecStart=/usr/bin/podman run --name ai-contained-m1-webui'
            r' --replace --rm --cgroups=split) '
            r'((?:(?:--pids-limit [0-9]+|--pull never|--ip [0-9.]+) ){3})(.+)',line)
        if not match:
            return line
        prefix,group,tail=match.groups()
        pairs=re.findall(r'(--pids-limit [0-9]+|--pull never|--ip [0-9.]+) ',group)
        if len(pairs)!=3 or {pair.split(" ",1)[0] for pair in pairs}!={"--pids-limit","--pull","--ip"}:
            return line
        # A repeated option or ambiguous extra occurrence in the tail is
        # not an observed three-option permutation. Refuse normalization.
        if re.search(r'(?:^|\s)--(?:pids-limit|pull|ip)(?:[=\s]|$)',tail):
            return line
        return prefix+" "+" ".join(sorted(pairs))+" "+tail
    return "\n".join(line_normalized(line) for line in text.split("\n"))


def match_generated(config,loaded,generate=switchback.generated_legacy,attempts=48):
    # Both sides use the same narrow comparison. Keep raw fragment digests
    # for approval and drift checks; this does not modify loaded unit bytes.
    canonical={unit:normalize_legacy_webui(unit,text) for unit,text in loaded.items()}
    def normalized_generation(config,wanted):
        return {unit:normalize_legacy_webui(unit,text)
                for unit,text in generate(config,wanted).items()}
    return switchback.match_generated(config,canonical,generate=normalized_generation,attempts=attempts)


def verify(config,expected,query,*,check,runtime=None,assert_check=stage.assert_loaded,
           generate=switchback.generated_legacy,native=native_verify,attempts=48,
           allow_inactive_network=False):
    if check() is not True:
        raise Error("Effective policy verification requires quiescence")
    first=observe(config,expected,query,runtime=runtime,assert_check=assert_check,
                  allow_inactive_network=allow_inactive_network)
    records,fragments=first
    if not fragments:
        raise Error("No generated services to verify")
    if match_generated(config,fragments,generate=generate,attempts=attempts) is not True:
        raise Error("Independent generated comparison failed")
    if native([records[u]["fragment"] for u in sorted(records)]) is not True:
        raise Error("Native verification failed")
    if check() is not True or observe(config,expected,query,runtime=runtime,assert_check=assert_check,
                  allow_inactive_network=allow_inactive_network)!=first:
        raise Error("Effective unit policy changed during verification")
    return {"passed":True,"units":records,"generated_units":sorted(fragments),
            "configuration_sha256":cfg.core_build.canonical(expected),
            "both_roles_blocked":True,"native_systemd_verify_passed":True}


class Manager:
    """Allow only reviewed user-manager operations; never shell execution."""
    def __init__(self,root,config,query,*,run=migration_commands.invoke):
        self.root=cfg.safe_dir(Path(root),private=True)
        self.config=config
        self.query=query
        self.run=run

    def command(self,*args):
        # A stop may target a canonical ordered subset of exactly one role.
        # Missing units before staging are not errors; the caller observes
        # them separately. Never allow a foreign unit or the retained bridge.
        stop=args[:1]==("stop",) and len(args)>1 and any(
            tuple(u for u in units if u in args[1:])==args[1:]
            for units in (tx.OLD,tx.NEW))
        if not stop and args not in (("daemon-reload",),("start",tx.NEW[0]),("start",tx.OLD[0])):
            raise Error("Unreviewed user-manager mutation")
        if args[0]=="start":
            role="new" if args[1]==tx.NEW[0] else "legacy"
            if guard.verify(self.config)!=role:
                raise Error("Startup role is not permitted")
        elif args[0]=="stop" and guard.verify(self.config) is not None:
            raise Error("Both roles must be fenced before stop")
        return self.run(("systemctl","--user",*args),self.root,600)

    def fence_existing(self):
        # Used on retry and on already guarded installations.
        guard.block_all(self.config)
        if guard.verify(self.config) is not None:
            raise Error("Unable to block both roles")
        return True

    def bootstrap(self,reviewed,check):
        """Install initial exact guards only when independently approved.

        No retry of partial guard publication. Caller must separately handle
        interrupted initial installation before exposing generalized migrate.
        """
        if (check() is not True or migration_storage.guard_preview(self.config)!=reviewed
                or reviewed["blockers"]):
            raise Error("Initial guard installation not reviewed")
        if any(self.query("show",u,"-p","LoadState","--value")!="not-found"
               for u in tx.NEW):
            raise Error("New units already present without verified fences")
        guard.install(self.config,reviewed)
        self.command("daemon-reload")
        guard.verify_loaded(self.config,self.query,tx.OLD)
        return self.fence_existing()

    def stop_role(self,units):
        if units not in (tx.OLD,tx.NEW) or guard.verify(self.config) is not None:
            raise Error("Unreviewed or unfenced role stop")
        loaded=[]
        for unit in units:
            load=self.query("show",unit,"-p","LoadState","--value")
            active=self.query("show",unit,"-p","ActiveState","--value")
            if load=="not-found" and active=="inactive":
                continue
            if load!="loaded":
                raise Error("Unrecognized unit state during containment: "+unit)
            loaded.append(unit)
        if loaded:
            # Check every loaded unit before submitting a single stop job.
            for unit in loaded:
                stop_scope(unit,self.query)
            self.command("stop",*loaded)
        return True

    def stop_both(self,check):
        self.fence_existing()
        # Attempt each exact role stop even if the other fails. No start or
        # reset-failed workaround without an explicitly reviewed policy.
        failures=[]
        interrupt=None
        for units in (tx.NEW,tx.OLD):
            try:
                self.stop_role(units)
            except BaseException as error:
                failures.append((units[0],error))
                if not isinstance(error,Exception) and interrupt is None:
                    interrupt=error
        if failures:
            error=interrupt or Error("Containment incomplete; role stops failed")
            for unit,failure in failures:
                diagnostic.note(error,unit+": "+diagnostic.detail(failure))
            if interrupt is not None:
                raise interrupt
            raise error from failures[0][1]
        if check() is not True:
            raise Error("Containment incomplete; stopped state not verified")
        return True

    def reset_reviewed_legacy_execution(self,check):
        """Clear only the exact, fenced and observed historical exit-143."""
        from lifecycle import migration_continue as prior
        if guard.verify(self.config) is not None or check() is not True:
            raise Error("Legacy Execution reset requires reviewed stopped state")
        prior.failure_state(self.query)
        return self.run(("systemctl","--user","reset-failed",prior.UNIT),self.root,60)

    def permit(self,role,check):
        guard.permit(self.config,role,check)
        return guard.verify(self.config)==role
