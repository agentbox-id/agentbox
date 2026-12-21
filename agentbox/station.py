"""Short-lived, two-party DIM sessions over the Ireland test WebSocket."""

import asyncio
from contextlib import AsyncExitStack

import aiohttp
from dimap import PlainKey, SymmetricAlgorithms
from dimples.common import HandshakeCommand, HandshakeState, MessageUtils, Station
from dimsdk import EntityType, Envelope, InstantMessage, SymmetricKey
from dimsdk.msg import SecureMessagePacker

from .messages import Contact, MessageError, Messages

ENDPOINT = "ws://dim.agentbox.id:9394/"
STATION_ID = "agentbox-ie-01@tHSmoAw4zNzMoSSGSZZPB74AL7WuRDDPR"


class StationClient:
    def __init__(self, local, visa_key, peer, *, timeout=15):
        if local.identifier == peer.identifier or visa_key is None:
            raise MessageError("Use two distinct test identities and a local Visa key")
        if any(c.identifier.type != EntityType.USER for c in (local, peer)):
            raise MessageError("Expected two DIM users")
        self.local, self.peer = local, peer
        self.messages = Messages(local, visa_key, peer)
        self.timeout = timeout
        self.stack = AsyncExitStack()
        self.ws = None

    async def __aenter__(self):
        try:
            async with asyncio.timeout(self.timeout):
                http = await self.stack.enter_async_context(aiohttp.ClientSession())
                self.ws = await self.stack.enter_async_context(
                    http.ws_connect(ENDPOINT, max_msg_size=65536,
                                    timeout=aiohttp.ClientWSTimeout(ws_close=1)))
                await self._handshake()
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *exc):
        await self.stack.aclose()

    async def _next(self):
        while True:
            frame = await self.ws.receive()
            if frame.type == aiohttp.WSMsgType.BINARY:
                data = frame.data
            elif frame.type == aiohttp.WSMsgType.TEXT:
                data = frame.data.encode()
            else:
                raise MessageError("Station connection closed")
            if data == b"PING":
                await self.ws.send_bytes(b"PONG")
            elif data not in (b"", b"OK", b"PONG", b"NOOP") and not data.startswith(b"ACK:"):
                return data

    async def _handshake(self):
        codec = self.messages
        cmd = HandshakeCommand.start()
        cmd.group = Station.EVERY
        env = Envelope.create(self.local.identifier, Station.ANY)
        offer = InstantMessage.create(env, cmd)
        MessageUtils.set_meta(meta=self.local.meta, msg=offer)
        MessageUtils.set_visa(visa=self.local.visa, msg=offer)
        await self.ws.send_bytes(await codec._seal(offer, PlainKey.new_key()))
        challenge = None
        while True:
            data = await self._next()
            reply = await codec.deserialize_message(data)
            if reply is None or str(reply.sender) != STATION_ID:
                raise MessageError("Unexpected station")
            if challenge is None:
                station = Contact(reply.sender, MessageUtils.get_meta(msg=reply),
                                  MessageUtils.get_visa(msg=reply))
                if station.meta is None or station.visa is None:
                    raise MessageError("Station identity documents missing")
                station.validate()
                codec._accounts.contacts[station.identifier] = station
            secure = await codec.verify(data, reply.sender)
            incoming = await SecureMessagePacker(codec).decrypt_message(secure, self.local.identifier)
            cmd = incoming.content
            if not isinstance(cmd, HandshakeCommand):
                raise MessageError("Expected a handshake command")
            if challenge is None and cmd.state == HandshakeState.Again and cmd.session:
                challenge = cmd.session
                restart = InstantMessage.create(
                    Envelope.create(self.local.identifier, reply.sender),
                    HandshakeCommand.restart(session=challenge))
                password = SymmetricKey.generate(algorithm=SymmetricAlgorithms.AES)
                await self.ws.send_bytes(await codec._seal(restart, password))
            elif challenge and cmd.state == HandshakeState.Success and cmd.session == challenge:
                return
            else:
                raise MessageError("Invalid station handshake state")

    async def send(self, text: str) -> None:
        packet = await self.messages.pack(self.peer.identifier, text)
        async with asyncio.timeout(self.timeout):
            await self.ws.send_bytes(packet)

    async def receive(self) -> str:
        async with asyncio.timeout(self.timeout):
            while True:
                data = await self._next()
                msg = await self.messages.deserialize_message(data)
                if msg is not None and msg.sender == self.peer.identifier:
                    if not msg.get("keys") and not msg.get("key"):
                        raise MessageError("Expected an encrypted peer packet")
                    return await self.messages.unpack(data, self.peer.identifier)
