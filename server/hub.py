"""Houdt de verbinding met de bridge op de Mac en stuurt opdrachten door."""
import asyncio
import itertools
import json


class BridgeOffline(Exception):
    pass


class Hub:
    def __init__(self):
        self.ws = None
        self.pending: dict[int, asyncio.Future] = {}
        self.ids = itertools.count(1)

    @property
    def online(self) -> bool:
        return self.ws is not None

    async def serve(self, ws):
        """Draait zolang de bridge verbonden is."""
        self.ws = ws
        try:
            async for raw in ws.iter_text():
                msg = json.loads(raw)
                fut = self.pending.pop(msg.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(msg)
        finally:
            self.ws = None
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(BridgeOffline("bridge verbroken"))
            self.pending.clear()

    async def call(self, op: str, timeout: float = 130, **args):
        if not self.ws:
            raise BridgeOffline("De Mac is niet bereikbaar (slaapt, offline of bridge uit).")
        i = next(self.ids)
        fut = asyncio.get_event_loop().create_future()
        self.pending[i] = fut
        await self.ws.send_text(json.dumps({"id": i, "op": op, "args": args}))
        try:
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self.pending.pop(i, None)
            raise BridgeOffline("Geen antwoord van de Mac binnen de tijd.")
        if not msg.get("ok"):
            return {"fout": msg.get("fout", "onbekende fout")}
        return msg.get("result")
