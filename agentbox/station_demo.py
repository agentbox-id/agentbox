"""Opt-in live smoke test, confined to two fresh, known accounts."""
import argparse
import asyncio
import secrets

from .demo import TestAccount
from .messages import MessageError, initialize
from .station import StationClient


async def online():
    a = await TestAccount.create("Agentbox Test A")
    b = await TestAccount.create("Agentbox Test B")
    async with StationClient(*a.reload()) as alice:
        print("A: station handshake accepted", flush=True)
        async with StationClient(*b.reload(), str(a.uid)) as bob:
            print("B: handshake accepted, A resolved by ID", flush=True)
            await alice.resolve(str(b.uid))
            print("A: B resolved by ID", flush=True)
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


async def offline():
    a = await TestAccount.create("Agentbox Test A")
    b = await TestAccount.create("Agentbox Test B")
    async with StationClient(*a.reload()):
        print("A: registered, now disconnecting", flush=True)
    async with StationClient(*b.reload(), str(a.uid)) as bob:
        token = secrets.token_hex(16)
        await bob.send(token)
        # Give the Station time to queue while A is disconnected.
        await asyncio.sleep(2)
        async with StationClient(*a.reload(), str(b.uid)) as alice:
            if await alice.receive() != token:
                raise MessageError("Unexpected deferred text")
            print("A: verified and decrypted after reconnect")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="live short disconnect test")
    mode.add_argument("--inviter-id", help="lookup a consenting test user by DIM ID")
    parser.add_argument("--send-test", action="store_true", help="submit one random test token")
    args = parser.parse_args()
    if args.send_test and not args.inviter_id:
        parser.error("--send-test requires --inviter-id")
    initialize()
    if args.inviter_id is not None:
        local = await TestAccount.create("Agentbox Test Guest")
        async with StationClient(*local.reload(), args.inviter_id) as client:
            print("Verified inviter ID, Meta and Visa")
            if args.send_test:
                await client.send(secrets.token_hex(16))
                print("Submitted encrypted test token; peer delivery unconfirmed")
    elif args.offline:
        await offline()
    else:
        await online()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        # SDK errors can contain key material or packet bodies.
        raise SystemExit(f"Station test failed ({type(exc).__name__})") from None
