# SPDX-License-Identifier: GPL-3.0-only
"""Bounded validation of the exact adopted local stack; no downloads or writes
to user files. Authentication can create normal application session state."""
import json
import os
from pathlib import Path
import time
from lifecycle import adoption_preview as adoption, adoption_checks, preview
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_quiescence as quiet, migration_transaction as tx
from lifecycle import migration_commands, migration_rollback, migration_reserve

Error = cfg.Error
CAPS = """from pathlib import Path
for path in ('/proc/1/status','/proc/self/status'):
    fields=dict(line.split(':',1) for line in Path(path).read_text().splitlines() if ':' in line)
    if not (all(int(fields[k].strip(),16)==0 for k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb'))):
        raise SystemExit('Runtime security probe failed')
    if not (fields['NoNewPrivs'].strip()=='1'):
        raise SystemExit('Runtime security probe failed')
print('ok')
"""
INTERFACES = """import json,socket
from pathlib import Path
if not (len(Path('/proc/net/route').read_text().splitlines())==1):
    raise SystemExit('Runtime security probe failed')
p=Path('/proc/net/ipv6_route')
if not (not p.exists() or all(line.split()[-1]=='lo' for line in p.read_text().splitlines())):
    raise SystemExit('Runtime security probe failed')
print(json.dumps(sorted(n for _,n in socket.if_nameindex())))
"""
WEB = """import asyncio,os,aiohttp,stat
async def main():
    base='http://127.0.0.1:8080'
    machine=base+'/api/v1/machines/ai-contained-execution'
    if not (os.statvfs('/ipc').f_flag & os.ST_RDONLY):
        raise SystemExit('Runtime security probe failed')
    if not (stat.S_ISSOCK(os.lstat('/ipc/terminal.sock').st_mode)):
        raise SystemExit('Runtime security probe failed')
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),trust_env=False) as c:
        async with c.get('http://10.203.71.2:11435/api/tags') as r:
            if not (r.status==200):
                raise SystemExit('Runtime security probe failed')
            models=(await r.json())['models']
            if not (isinstance(models,list) and len(models)>0):
                raise SystemExit('Runtime security probe failed')
        async with c.get('http://10.203.71.2:11435/api/version') as r:
            if not (r.status==200 and (await r.json())['version']):
                raise SystemExit('Runtime security probe failed')
        async with c.get(base+'/api/v1/machines/') as r:
            if not (r.status in (401,403)):
                raise SystemExit('Runtime security probe failed')
        async with c.post(base+'/api/v1/auths/signin',json={
            'email':os.environ['WEBUI_ADMIN_EMAIL'],'password':os.environ['WEBUI_ADMIN_PASSWORD']}) as r:
            if not (r.status==200):
                raise SystemExit('Runtime security probe failed')
            headers={'Authorization':'Bearer '+(await r.json())['token']}
        async with c.get(base+'/api/v1/machines/',headers=headers) as r:
            if not (r.status==200):
                raise SystemExit('Runtime security probe failed')
            machines=await r.json()
            if not ([m['id'] for m in machines]==['ai-contained-execution']):
                raise SystemExit('Runtime security probe failed')
            if not ('key' not in machines[0]):
                raise SystemExit('Runtime security probe failed')
        async with c.get(base+'/api/config',headers=headers) as r:
            if not (r.status==200):
                raise SystemExit('Runtime security probe failed')
            f=(await r.json())['features']
            if not (f['enable_machines'] and f['enable_tool_servers']):
                raise SystemExit('Runtime security probe failed')
            if not (not f['enable_tools'] and not f['enable_functions']):
                raise SystemExit('Runtime security probe failed')
        async with c.post(machine+'/execute?wait=5',headers=headers,json={'command':'printf AI_CONTAINED_MIGRATION_OK'}) as r:
            if not (r.status==200):
                raise SystemExit('Runtime security probe failed')
            result=await r.json()
            if not (result['exit_code']==0 and 'AI_CONTAINED_MIGRATION_OK' in str(result['output'])):
                raise SystemExit('Runtime security probe failed')
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path='/ipc/terminal.sock'),
                                      timeout=aiohttp.ClientTimeout(total=10),trust_env=False) as u:
            async with u.get('http://localhost/health') as r:
                if not (r.status==200):
                    raise SystemExit('Runtime security probe failed')
            async with u.post('http://localhost/execute',json={'command':'true'}) as r:
                if not (r.status==401):
                    raise SystemExit('Runtime security probe failed')
    print('ok')
asyncio.run(main())
"""


def names_for(role):
    if role == "new":
        return {c: "ai-contained-" + c for c in adoption.NAMES}
    if role == "legacy":
        return dict(adoption.NAMES)
    raise Error("Unexpected runtime role")


def mount_policy(component, rows, volumes, ipc):
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return False
    expected = {volumes[k]: (dest, rw) for k, (dest, rw) in adoption.MOUNTS[component].items()}
    actual, binds = {}, []
    for row in rows:
        kind = row.get("Type")
        if kind == "volume":
            name = row.get("Name")
            if name in actual or type(row.get("RW")) is not bool:
                return False
            actual[name] = (row.get("Destination"), row["RW"])
        elif kind == "bind":
            binds.append((row.get("Source"), row.get("Destination"), row.get("RW")))
        elif kind != "tmpfs":
            return False
    wanted = [] if component == "inference" else [(str(ipc), "/ipc", component == "execution")]
    return actual == expected and binds == wanted


def port_policy(component, bindings):
    if bindings is None:
        bindings = {}
    if not isinstance(bindings, dict):
        return False
    actual = {key: value for key, value in bindings.items() if value not in (None, [])}
    if component != "webui":
        return not actual
    if set(actual) != {"8080/tcp"} or not isinstance(actual["8080/tcp"], list) or len(actual["8080/tcp"]) != 1:
        return False
    item = actual["8080/tcp"][0]
    return isinstance(item, dict) and item.get("HostIp") == "127.0.0.1" and item.get("HostPort") == "18080"


def validate(config, root, role, images, volumes, query, podman, preparation,
             *, run=migration_commands.invoke, sleep=time.sleep, clock=time.monotonic,
             protected_volumes=None, mode="nvidia"):
    names = names_for(role)
    if set(images) != set(names) or set(volumes) != set(adoption.VOLUMES):
        raise Error("Incomplete runtime identity mapping")
    active = set(tx.NEW) if role == "new" else quiet.ACTIVE_LEGACY
    inactive = set(tx.OLD + tx.NEW) - active
    ipc = Path(os.environ["XDG_RUNTIME_DIR"]) / ("ai-contained-ipc" if role == "new" else "ai-contained-m2-ipc")
    if mode not in ("cpu","nvidia"):
        raise Error("Unsupported runtime inference mode")
    if protected_volumes is None:
        # Historical controlled adapter retains its exact receipt checks.
        reserve_intent, _ = migration_reserve.read_reserve(root, preparation)
        rollback_names = set(reserve_intent["fresh_volumes"].values())
        disposable_names = {item["volume"] for item in reserve_intent["verified_disposable_restores"]["restored"].values()}
        protected = rollback_names | disposable_names
        allowed_reserve = {} if role == "new" else {
            volumes[key]: names[component] for component, mounts in adoption.MOUNTS.items()
            for key in mounts if key != "models"}
    else:
        from lifecycle import migration_mapping as mapped
        mapped.checked(volumes)
        protected = set(protected_volumes)
        if not set(volumes.values()) <= protected:
            raise Error("Incomplete protected live volume inventory")
        allowed_reserve = {volumes[key]: names[component]
                           for component,mounts in adoption.MOUNTS.items() for key in mounts}
    def state_check():
        if guard.verify(config) != role:
            raise Error("Deployment authorization changed")
        states, jobs, known, consumers, binds, network = quiet.observe(
            query, podman, allow_stopped=preparation["approved_stopped_external_ids"])
        if (any(states[u] != {"load": "loaded", "active": "active"} for u in active)
                or any(states[u]["active"] != "inactive" for u in inactive)
                or known != set(names.values()) or jobs or not network
                or binds["blocking_bind_mounts"] or binds["unmatched_stopped_approval_count"]
                or binds["unreviewed_mount_types"]):
            raise Error("Unexpected live deployment state or external writer")
        for key, volume in volumes.items():
            component = next(c for c, mounts in adoption.MOUNTS.items() if key in mounts)
            actual = podman("ps", "--all", "--filter", "volume=" + volume, "--format", "{{.Names}}")
            if actual != names[component]:
                raise Error("Unexpected live volume consumer: " + key)
        for volume, found in consumers.items():
            if volume not in volumes.values() and found:
                raise Error("Unexpected original or inactive volume consumer")
        migration_rollback.no_target_consumers(podman, protected,
            preparation["approved_stopped_external_ids"], expected_named=allowed_reserve)
        if set(podman("ps", "--all", "--filter", "network=ai-contained-m1-net", "--format", "{{.Names}}").splitlines()) != {
                names["inference"], names["webui"]}:
            raise Error("Unexpected live bridge membership")
    return validate_components(root, role, names, images, volumes, ipc, query, podman,
                               state_check, mode=mode, run=run, sleep=sleep, clock=clock)


def validate_components(root, role, names, images, volumes, ipc, query, podman,
                        state_check, *, mode, network_name="ai-contained-m1-net",
                        allow_empty_models=False, run=migration_commands.invoke,
                        sleep=time.sleep, clock=time.monotonic):
    """Shared live security and authenticated application probes."""
    web_probe = WEB.replace(" and len(models)>0", "") if allow_empty_models else WEB
    def prop(name, field):
        return podman("container", "inspect", "--format", "{{" + field + "}}", name)
    def obj(name, field):
        return json.loads(prop(name, "json " + field))
    def probe(name, code):
        # Fixed scripts only, with no credentials in args or output. Keep
        # failure stderr private, as with other scoped command diagnostics.
        if name not in names.values() or code not in (CAPS, INTERFACES, web_probe):
            raise Error("Unreviewed runtime probe")
        return run(("podman", "--remote=false", "exec", name, "python", "-I", "-B", "-c", code), root, 120)
    state_check()
    deadline = clock() + 360
    while True:
        states = [prop(name, ".State.Running") + " " + prop(name, ".State.Health.Status") for name in names.values()]
        if states == ["true healthy"] * 3:
            break
        if any(not s.startswith("true ") for s in states) or clock() >= deadline:
            raise Error("Runtime health not established")
        sleep(2)
    labels = set()
    for component, name in names.items():
        if preview.normalize_id(prop(name, ".Image")) != images[component]:
            raise Error("Unexpected running image: " + component)
        if not mount_policy(component, obj(name, ".Mounts"), volumes, ipc):
            raise Error("Unexpected runtime mounts: " + component)
        if (prop(name, ".HostConfig.ReadonlyRootfs") != "true"
                or prop(name, ".HostConfig.Privileged") != "false"
                or obj(name, ".EffectiveCaps") not in (None, [])
                or obj(name, ".BoundingCaps") not in (None, [])
                or "no-new-privileges" not in (obj(name, ".HostConfig.SecurityOpt") or [])):
            raise Error("Unexpected runtime security policy: " + component)
        if not port_policy(component, obj(name, ".NetworkSettings.Ports")) or not port_policy(component, obj(name, ".HostConfig.PortBindings")):
            raise Error("Unexpected published ports: " + component)
        label = prop(name, ".ProcessLabel")
        if "container_t:" not in label or label in labels:
            raise Error("Missing distinct SELinux container label")
        labels.add(label)
        if probe(name, CAPS) != "ok":
            raise Error("Runtime capability probe failed: " + component)
        networks = obj(name, ".NetworkSettings.Networks")
        if component == "execution":
            evidence = adoption_checks.execution_network(prop(name, ".HostConfig.NetworkMode"), networks,
                                                          json.loads(probe(name, INTERFACES)))
            if not evidence["passed"]:
                raise Error("Execution network isolation failed")
        else:
            ip = "10.203.71.2" if component == "inference" else "10.203.71.3"
            if not isinstance(networks, dict) or set(networks) != {network_name} or networks[network_name].get("IPAddress") != ip:
                raise Error("Unexpected bridge endpoint: " + component)
    run(("podman", "--remote=false", "exec", names["inference"], "python", "/opt/ai-contained/health.py"), root, 30)
    if probe(names["webui"], web_probe) != "ok":
        raise Error("Authenticated application runtime validation failed")
    state_check()
    if any(prop(name, ".State.Health.Status") != "healthy" for name in names.values()):
        raise Error("Runtime health changed during validation")
    return {"passed": True, "role": role, "healthy_components": sorted(names),
            "images": images, "mounts_verified": True, "security_and_network_verified": True,
            "nvidia_health_probe_passed": mode == "nvidia", "model_inventory_access_verified": True,
            "authenticated_webui_execution_verified": True, "model_generation_tested": False,
            "host_policy_changed": False}
