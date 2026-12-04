"""Course SDK message extensions and loopback endpoints; servers are in sdk_server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from contextlib import asynccontextmanager

import uvicorn
from nlip_sdk.nlip_security_extensions import (
    SecurityDecision,
    SecurityExtension,
    SecurityExtensionManager,
)


def unpack(message):
    return json.loads(message.extract_text(language=None))


class PassThroughMessageExtension(SecurityExtension):
    def __init__(self, trace):
        self.trace = trace

    async def evaluate(self, event):
        body = unpack(event.message)
        self.trace.child(run_id=body["run_id"], task_id=body["task_id"]).emit(
            "message_hook",
            point=event.point.value,
            component=event.component,
            session_id=event.session.id,
            peer=event.peer,
            message=event.message.to_dict(),
        )
        return SecurityDecision.allow()


def message_security(identity, trace):
    # Use the real manager's public registration API; no replacement hook layer.
    from nlip_sdk.nlip_security_extensions import EnforcementPoint

    manager = SecurityExtensionManager(identity)
    manager.register(
        "pass_through", PassThroughMessageExtension(trace), list(EnforcementPoint)
    )
    return manager


class EmbeddedServer(uvicorn.Server):
    """A uvicorn server owned by its caller, which stops it through should_exit.

    uvicorn's serve() installs its own SIGINT/SIGTERM handlers and restores the
    previous ones on exit. Two servers started together restore each other's
    handlers, leaving a stopped server's handler installed, so the hosting process
    (the demo app's web server) would no longer stop on Ctrl+C.
    """

    @contextlib.contextmanager
    def capture_signals(self):
        yield


@asynccontextmanager
async def local_endpoints(make_servers, names=("main", "peer")):
    """Real HTTP on OS-assigned loopback ports, one per name; no ASGI/mock client
    transport. make_servers(endpoints) returns {name: server}."""
    sockets = []
    runners = []
    tasks = []
    servers = {}
    try:
        for _ in names:
            sock = socket.socket()
            sockets.append(sock)
            sock.bind(("127.0.0.1", 0))
            sock.listen(128)
            sock.setblocking(False)
        endpoints = {
            name: f"http://127.0.0.1:{sock.getsockname()[1]}"
            for name, sock in zip(names, sockets)
        }
        servers = make_servers(endpoints)
        for name, sock in zip(names, sockets):
            config = uvicorn.Config(
                servers[name].create_nlip_app(),
                log_level="critical",
                access_log=False,
                lifespan="on",
                ws="none",
            )
            runner = EmbeddedServer(config)
            runners.append(runner)
            tasks.append(asyncio.create_task(runner.serve(sockets=[sock])))
        async with asyncio.timeout(10):
            while not all(r.started for r in runners):
                for task in tasks:
                    if task.done():
                        await task
                        raise RuntimeError("local_endpoint_start_failed")
                await asyncio.sleep(0.01)
        yield endpoints
    finally:
        # Drain/cancel model work before sealing run artifacts, including work
        # whose HTTP caller has already timed out or disconnected.
        await asyncio.gather(*(server.shutdown() for server in servers.values()))
        for runner in runners:
            runner.should_exit = True
        if tasks:
            try:
                async with asyncio.timeout(10):
                    await asyncio.gather(*tasks)
            except TimeoutError:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        for sock in sockets:
            sock.close()
