"""Opt-in live smoke test, confined to two fresh, known accounts."""
import asyncio
import secrets

from .demo import TestAccount
from .messages import MessageError, initialize
from .station import StationClient


async def main():
    initialize()
    a = await TestAccount.create("Agentbox Test A")
    b = await TestAccount.create("Agentbox Test B")
    async with StationClient(*a.reload(), b.contact()) as alice:
        print("A: station handshake accepted", flush=True)
        async with StationClient(*b.reload(), a.contact()) as bob:
            print("B: station handshake accepted", flush=True)
            for sender, receiver, label in ((alice, bob, "A -> B"), (bob, alice, "B -> A")):
                challenge = secrets.token_hex(16)
                await sender.send(challenge)
                text = await receiver.receive()
                if text != challenge:
                    raise MessageError("Challenge mismatch")
                await receiver.send(text)
                if await sender.receive() != challenge:
                    raise MessageError("Echo mismatch")
                print(label + ": challenge and echo verified", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
