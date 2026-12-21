import asyncio
import unittest

from dimsdk.msg import SecureMessagePacker

from agentbox.demo import TestAccount
from agentbox.messages import Contact, MessageError, Messages, MissingVisaKey, initialize


class MessagingTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.alice = asyncio.run(TestAccount.create("Alice"))
        cls.bob = asyncio.run(TestAccount.create("Bob"))

    async def test_peer_round_trip(self):
        a, b = self.alice, self.bob
        text = "Hello from a disposable sender"
        packet = await Messages(*a.reload(), b.contact()).pack(b.uid, text)
        self.assertNotIn(text.encode(), packet)
        reader = Messages(*b.reload(), a.contact())
        self.assertEqual(await reader.unpack(packet, a.uid), text)

    async def test_self_after_identity_and_visa_reload(self):
        a = self.alice
        packet = await Messages(*a.reload()).pack(a.uid, "Tomorrow")
        contact, no_key = a.reload(identity_only=True)
        self.assertEqual(contact.identifier, a.uid)
        self.assertIsNone(no_key)
        partial = Messages(contact, no_key)
        verified = await partial.verify(packet, a.uid)
        # Check dimples itself, independently of the adapter's missing-key guard.
        with self.assertRaisesRegex(ValueError, "failed to decrypt message keys"):
            await SecureMessagePacker(partial).decrypt_message(verified, a.uid)
        with self.assertRaises(MissingVisaKey):
            await partial.unpack(packet, a.uid)
        restored = Messages(*a.reload())
        self.assertEqual(await restored.unpack(packet, a.uid), "Tomorrow")

    async def test_wrong_party(self):
        a, b = self.alice, self.bob
        sender = Messages(*a.reload(), b.contact())
        packet = await sender.pack(b.uid, "For Bob")
        with self.assertRaisesRegex(MessageError, "Unexpected"):
            await sender.unpack(packet, a.uid)
        reader = Messages(*b.reload(), a.contact())
        with self.assertRaisesRegex(MessageError, "Unexpected"):
            await reader.unpack(packet, b.uid)

    async def test_mismatched_signature(self):
        a, b = self.alice, self.bob
        sender = Messages(*a.reload(), b.contact())
        reader = Messages(*b.reload(), a.contact())
        first = await reader.deserialize_message(await sender.pack(b.uid, "First"))
        other = await reader.deserialize_message(await sender.pack(b.uid, "Second"))
        first["signature"] = other["signature"]
        with self.assertRaisesRegex(MessageError, "Invalid message signature"):
            await reader.unpack(await reader.serialize_message(first), a.uid)

    async def test_mismatched_visa_key(self):
        local, _ = self.alice.reload()
        _, wrong_key = self.bob.reload()
        with self.assertRaisesRegex(MessageError, "does not match"):
            Messages(local, wrong_key)

    async def test_unrelated_visa(self):
        local = self.alice.contact()
        with self.assertRaisesRegex(MessageError, "Invalid Visa"):
            Contact(local.identifier, local.meta, self.bob.contact().visa).validate()

    async def test_unknown_peer(self):
        with self.assertRaisesRegex(MessageError, "Unknown recipient"):
            await Messages(*self.alice.reload()).pack(self.bob.uid, "Hello")
