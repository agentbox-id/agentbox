import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
from dimples import DocumentCommand
from dimsdk import Document

from agentbox.demo import TestAccount
from agentbox.messages import MessageError, initialize
from agentbox.station import StationClient, _contact


def frame(data):
    return SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=data)


class StationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.a = asyncio.run(TestAccount.create("A"))
        cls.b = asyncio.run(TestAccount.create("B"))

    def setUp(self):
        self.alice = StationClient(*self.a.reload(), self.b.contact())
        self.bob = StationClient(*self.b.reload(), self.a.contact())
        self.alice.ws = AsyncMock()
        self.bob.ws = AsyncMock()

    async def test_receive_skips_transport_frames(self):
        await self.alice.send("test echo")
        packet = self.alice.ws.send_bytes.call_args.args[0]
        self.assertNotIn(b"test echo", packet)
        self.bob.ws.receive.side_effect = [frame(b"PING"), frame(b"ACK:1"), frame(packet)]
        self.assertEqual(await self.bob.receive(), "test echo")
        self.bob.ws.send_bytes.assert_awaited_once_with(b"PONG")

    async def test_rejects_non_station_handshake(self):
        await self.alice.send("not a station")
        packet = self.alice.ws.send_bytes.call_args.args[0]
        self.bob.ws.receive.side_effect = [frame(packet), SimpleNamespace(type=aiohttp.WSMsgType.CLOSE)]
        with self.assertRaisesRegex(MessageError, "closed"):
            await self.bob._handshake()
        self.assertEqual(self.bob.drain_pending(), [packet])

    async def test_no_unencrypted_peer_frames(self):
        codec = self.alice.messages
        packet = await codec.pack(self.b.uid, "hello")
        msg = await codec.deserialize_message(packet)
        msg.pop("keys", None)
        msg.pop("key", None)
        self.bob.ws.receive.return_value = frame(await codec.serialize_message(msg))
        with self.assertRaisesRegex(MessageError, "encrypted peer"):
            await self.bob.receive()

    async def test_distinct_identities(self):
        with self.assertRaisesRegex(MessageError, "distinct"):
            StationClient(*self.a.reload(), self.a.contact())

    async def test_closed_socket(self):
        self.bob.ws.receive.return_value = SimpleNamespace(type=aiohttp.WSMsgType.CLOSE)
        with self.assertRaisesRegex(MessageError, "closed"):
            await self.bob.receive()

    def response(self):
        return DocumentCommand.response(identifier=self.a.uid, meta=self.a.meta,
                                        documents=[self.a.contact().visa])

    async def test_lookup_rejects_mismatched_identity(self):
        with self.assertRaises(MessageError):
            _contact(self.b.uid, self.response())
        wrong = DocumentCommand.response(identifier=self.a.uid, meta=self.b.meta,
                                         documents=[self.a.contact().visa])
        with self.assertRaises(MessageError):
            _contact(self.a.uid, wrong)

    async def test_invalid_visa_signature(self):
        visa = self.a.visa.copy_map()
        visa["signature"] = self.b.visa.to_map()["signature"]
        response = DocumentCommand.response(identifier=self.a.uid, meta=self.a.meta,
                                            documents=[Document.parse(visa)])
        with self.assertRaisesRegex(MessageError, "Invalid Visa"):
            _contact(self.a.uid, response)

    async def test_missing_and_ambiguous_documents(self):
        for docs in ([], [self.a.visa, self.b.visa]):
            response = DocumentCommand.response(identifier=self.a.uid, meta=self.a.meta,
                                                documents=docs)
            with self.assertRaises(MessageError):
                _contact(self.a.uid, response)
        with self.assertRaises(MessageError):
            _contact(self.a.uid, DocumentCommand.response(
                identifier=self.a.uid, documents=[self.a.visa]))

    async def test_peer_packets_before_lookup_result(self):
        guest = StationClient(*self.b.reload(), str(self.a.uid))
        self.assertIsNone(guest.peer)
        with self.assertRaises(MessageError):
            await guest.send("not verified")
        # Substitute only the Station; encrypt actual peer text with the SDK.
        station = await TestAccount.create("Mock Station")
        guest.station = station.uid
        guest.messages._accounts.contacts[station.uid] = station.contact()
        guest.ws = AsyncMock()
        first = await self.alice.messages.pack(self.b.uid, "one")
        second = await self.alice.messages.pack(self.b.uid, "two")
        from agentbox.messages import Messages
        response = await Messages(*station.reload(), self.b.contact()).pack(self.b.uid, "stub")
        guest.ws.receive.return_value = frame(b"\n".join([first, second, response]))
        guest._station_command = AsyncMock(return_value=self.response())
        peer = await guest.resolve(str(self.a.uid))
        self.assertEqual(peer.identifier, self.a.uid)
        self.assertEqual(await guest.receive(), "one")
        self.assertEqual(await guest.receive(), "two")
        self.assertEqual(guest.drain_pending(), [])
