# SPDX-License-Identifier: GPL-3.0-only
"""Bounded operator diagnostics without arbitrary exception payloads."""
from pathlib import Path
from lifecycle import core_build

Error=core_build.BuildError


def detail(error):
    if isinstance(error,Error):
        return "".join(c if c.isprintable() else "?" for c in str(error))[:1000]
    if isinstance(error,KeyboardInterrupt):
        return "operator interruption"
    if isinstance(error,EOFError):
        return "approval input ended"
    if isinstance(error,BlockingIOError):
        return "lifecycle lock or local resource busy"
    # Keep the exception type and final code location, not untrusted values.
    tb=error.__traceback__
    if tb is not None:
        while tb.tb_next is not None:
            tb=tb.tb_next
        return type(error).__name__+" at "+Path(tb.tb_frame.f_code.co_filename).name+":"+str(tb.tb_lineno)
    return type(error).__name__


def note(error,message):
    error.add_note(message)
    error._ai_contained_notes=notes(error)+(message,)


def notes(error):
    return tuple(getattr(error,"_ai_contained_notes",()))


def contain(host,error,step):
    note(error,"Failed stage: "+step)
    try:
        verified=host.containment()
    except BaseException as failure:
        note(error,"Containment incomplete or unverified: "+detail(failure))
        for message in notes(failure):
            note(error,message)
    else:
        note(error,"Containment: "+("verified" if verified is True else "not verified; inspect current state"))


def lock_runtime():
    # The historical builder bytes and lock filename are bound to evidence.
    try:
        return core_build.lock_runtime()
    except BlockingIOError:
        raise Error("Another lifecycle/build operation holds the lock; no transaction started by this invocation") from None


def memory_profile(mode):
    # Advisory only: cgroup limits are maxima, not memory reservations.
    totals={}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key,_,value=line.partition(":")
            if key in ("MemTotal","SwapTotal"):
                fields=value.split()
                if len(fields)==2 and fields[1]=="kB":
                    totals[key]=int(fields[0])*1024
    except (OSError,ValueError):
        totals={}
    return {"host_ram_bytes":totals.get("MemTotal"),"host_swap_bytes":totals.get("SwapTotal"),
            "inference_ram_limit_gib":24 if mode=="nvidia" else 20,
            "inference_swap_limit_gib":4 if mode=="nvidia" else 0,
            "webui_ram_limit_gib":2,"execution_ram_limit_gib":2,
            "scope":"Advisory ceilings, not reservations or hardware acceptance"}
