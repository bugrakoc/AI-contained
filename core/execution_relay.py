# SPDX-License-Identifier: GPL-3.0-only
"""Candidate fixed-destination HTTP/WebSocket byte relay for WebUI's loopback."""
import asyncio

HOST = "127.0.0.1"
PORT = 18081
SOCKET = "/ipc/terminal.sock"
MAX_CONNECTIONS = 32
IDLE_TIMEOUT = 600
active = 0


async def close(writer):
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 2)
    except (OSError, TimeoutError):
        pass


async def relay(reader, writer):
    global active
    if active >= MAX_CONNECTIONS:
        await close(writer)
        return
    active += 1
    upstream = None
    tasks = []
    try:
        remote_reader, upstream = await asyncio.wait_for(
            asyncio.open_unix_connection(SOCKET), 5
        )
        last_activity = asyncio.get_running_loop().time()

        async def pump(source, destination):
            nonlocal last_activity
            while chunk := await source.read(65536):
                last_activity = asyncio.get_running_loop().time()
                destination.write(chunk)
                await destination.drain()
            if destination.can_write_eof():
                destination.write_eof()
                await destination.drain()

        async def watchdog():
            while True:
                await asyncio.sleep(10)
                if asyncio.get_running_loop().time() - last_activity > IDLE_TIMEOUT:
                    raise TimeoutError("Idle connection")

        tasks = [asyncio.create_task(pump(reader, upstream)),
                 asyncio.create_task(pump(remote_reader, writer)),
                 asyncio.create_task(watchdog())]
        pending = set(tasks)
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            if all(t.done() for t in tasks[:2]):
                break
    except (OSError, TimeoutError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if upstream is not None:
            await close(upstream)
        await close(writer)
        active -= 1


async def main():
    server = await asyncio.start_server(relay, HOST, PORT, backlog=32)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
