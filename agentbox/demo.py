"""Disposable, in-memory DIM accounts. Never pass real keys to this demo."""

import asyncio
import json

from dimax.protocol import MetaType
from dimples.common.dbi import PrivateKeyDBI
from dimples.common.register import Register
from dimsdk import Document, EntityType, Meta, PrivateKey

from .messages import Contact, Messages, MissingVisaKey, initialize


class TestAccount:
    """The four database callbacks needed by dimples.Register, for one user."""

    def __init__(self):
        self.keys = {}

    async def save_private_key(self, key, user, key_type):
        self.keys[key_type] = key
        return True

    async def save_meta(self, meta, identifier):
        self.meta = meta
        return True

    async def save_document(self, document, identifier):
        self.visa = document
        return True

    @classmethod
    async def create(cls, name):
        account = cls()
        account.uid = await Register(account).create_user(name, None)
        return account

    def contact(self):
        meta = Meta.parse(json.loads(json.dumps(self.meta.to_map())))
        visa = Document.parse(json.loads(json.dumps(self.visa.to_map())))
        return Contact(self.uid, meta, visa)

    def reload(self, *, identity_only=False):
        # Round-trip each SDK object in memory. Never print or persist these maps.
        root = PrivateKey.parse(json.loads(json.dumps(self.keys[PrivateKeyDBI.META].to_map())))
        meta = Meta.generate(version=MetaType.ETH, private_key=root)
        uid = meta.generate_id(EntityType.USER)
        if uid != self.uid:
            raise ValueError("Identity changed during reload")
        local = Contact(uid, meta, self.contact().visa)
        visa_key = None
        if not identity_only:
            visa_key = PrivateKey.parse(json.loads(json.dumps(self.keys[PrivateKeyDBI.VISA].to_map())))
        return local, visa_key


async def main():
    initialize()
    alice = await TestAccount.create("Alice")
    bob = await TestAccount.create("Bob")
    sender = Messages(*alice.reload(), bob.contact())
    hello = await sender.pack(bob.uid, "Hello, Bob")
    reminder = await sender.pack(alice.uid, "Check for a reply tomorrow")
    del sender

    receiver = Messages(*bob.reload(), alice.contact())
    if await receiver.unpack(hello, alice.uid) != "Hello, Bob":
        raise RuntimeError("Peer round trip failed")
    print("Peer: verified and decrypted after reload")

    partial = Messages(*alice.reload(identity_only=True))
    try:
        await partial.unpack(reminder, alice.uid)
    except MissingVisaKey:
        print("Self: ID restored and signature verified; missing Visa private key")
    else:
        raise RuntimeError("Unexpected identity-only decryption")

    restored = Messages(*alice.reload())
    if await restored.unpack(reminder, alice.uid) != "Check for a reply tomorrow":
        raise RuntimeError("Self round trip failed")
    print("Self: original packet decrypted after Visa key reload")


if __name__ == "__main__":
    asyncio.run(main())
