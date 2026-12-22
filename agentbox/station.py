"""Short-lived, two-party DIM sessions over the Ireland test WebSocket."""

import asyncio
import warnings
from collections import deque
from contextlib import AsyncExitStack

import aiohttp
from dimap import PlainKey, SymmetricAlgorithms
from dimax.protocol import Visa
from dimples import DocumentCommand, ReceiptCommand
from dimples.common import HandshakeCommand, HandshakeState, MessageUtils, Station
from dimsdk import ID, EntityType, Envelope, InstantMessage, SymmetricKey
from dimsdk.msg import SecureMessagePacker

from .messages import Contact, MessageError, Messages

ENDPOINT = "ws://dim.agentbox.id:9394/"
STATION_ID = "agentbox-ie-01@tHSmoAw4zNzMoSSGSZZPB74AL7WuRDDPR"


def _user_id(value):
    try:
        uid = ID.parse(value) if isinstance(value, str) else value
    except (ValueError, AssertionError):
        raise MessageError("Invalid DIM user ID") from None
    if (not isinstance(uid, ID) or uid.type != EntityType.USER or uid.is_broadcast
            or uid.terminal or str(value) != str(uid)):
        raise MessageError("Expected a canonical DIM user ID without a terminal")
    return uid


def _contact(expected, response):
    if response.identifier != expected or response.meta is None:
        raise MessageError("Missing or mismatched document identity")
    docs = response.documents
    if not docs or len(docs) != 1 or not isinstance(docs[0], Visa):
        raise MessageError("Expected exactly one signed Visa")
    peer = Contact(expected, response.meta, docs[0])
    peer.validate()
    return peer


class StationClient:
    def __init__(self, local, visa_key, peer=None, *, timeout=15):
        self.peer = peer if isinstance(peer, Contact) else None
        self.target = None if peer is None else _user_id(peer.identifier if self.peer else peer)
        if local.identifier == self.target or visa_key is None:
            raise MessageError("Use two distinct test identities and a local Visa key")
        self.local = local
        _user_id(local.identifier)
        self.messages = Messages(local, visa_key, *([self.peer] if self.peer else []))
        self.station = None
        self.pending = deque()
        self.receipts = deque(maxlen=128)
        self._frames = deque()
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
                if self.target is not None and self.peer is None:
                    await self.resolve(self.target)
            return self
        except BaseException:
            await self.stack.aclose()
            self._warn_pending()
            raise

    async def __aexit__(self, *exc):
        await self.stack.aclose()
        self._warn_pending()

    def _warn_pending(self):
        if self.pending or self._frames:
            warnings.warn("Unread DIM packets retained on this client; call drain_pending()",
                          RuntimeWarning, stacklevel=2)

    def drain_pending(self):
        """Take ownership of unprocessed packets, without trusting or decrypting them."""
        packets = [*self.pending, *self._frames]
        self.pending.clear()
        self._frames.clear()
        return packets

    async def _next(self):
        while True:
            if self._frames:
                return self._frames.popleft()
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
                if data.startswith(b"{"):
                    self._frames.extend(line for line in data.splitlines() if line.strip())
                else:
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
                self._defer(data)
                if reply is not None and reply.sender.type == EntityType.USER:
                    continue
                raise MessageError("Unexpected station")
            if challenge is None:
                station = Contact(reply.sender, MessageUtils.get_meta(msg=reply),
                                  MessageUtils.get_visa(msg=reply))
                if station.meta is None or station.visa is None:
                    raise MessageError("Station identity documents missing")
                station.validate()
                self.station = station.identifier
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

    def _defer(self, data):
        self.pending.append(data)
        if len(self.pending) > 128:
            raise MessageError("Too many pending packets; drain_pending() required")

    async def _station_command(self, data):
        secure = await self.messages.verify(data, self.station)
        result = await SecureMessagePacker(self.messages).decrypt_message(
            secure, self.local.identifier)
        if result is None:
            raise MessageError("Could not read Station response")
        cmd = result.content
        if isinstance(cmd, ReceiptCommand):
            self.receipts.append(cmd)
        return cmd

    async def resolve(self, inviter_id) -> Contact:
        """Resolve the one expected peer, retaining other packets in arrival order."""
        uid = _user_id(inviter_id)
        if uid == self.local.identifier or (self.target is not None and self.target != uid):
            raise MessageError("Unexpected lookup target")
        if self.peer is not None:
            return self.peer
        if self.station is None:
            raise MessageError("Connect before resolving a peer")
        codec = self.messages
        query = DocumentCommand.query(identifier=uid, last_time=None)
        msg = InstantMessage.create(Envelope.create(self.local.identifier, self.station), query)
        async with asyncio.timeout(self.timeout):
            password = SymmetricKey.generate(algorithm=SymmetricAlgorithms.AES)
            await self.ws.send_bytes(await codec._seal(msg, password))
            while True:
                data = await self._next()
                response = await codec.deserialize_message(data)
                if response is None or response.sender != self.station:
                    self._defer(data)
                    continue
                cmd = await self._station_command(data)
                if isinstance(cmd, DocumentCommand):
                    peer = _contact(uid, cmd)
                    codec._accounts.contacts[uid] = peer
                    self.peer, self.target = peer, uid
                    return peer
                if isinstance(cmd, ReceiptCommand):
                    if cmd.original_sn == query.sn:
                        raise MessageError("Station could not resolve the requested user")
                    continue
                self._defer(data)

    async def send(self, text: str) -> None:
        if self.peer is None:
            raise MessageError("Resolve a peer before sending")
        packet = await self.messages.pack(self.peer.identifier, text)
        async with asyncio.timeout(self.timeout):
            await self.ws.send_bytes(packet)

    async def receive(self) -> str:
        if self.peer is None:
            raise MessageError("Resolve a peer before receiving")
        async with asyncio.timeout(self.timeout):
            for index, data in enumerate(self.pending):
                msg = await self.messages.deserialize_message(data)
                if msg is not None and msg.sender == self.peer.identifier:
                    text = await self._open(data, msg)
                    del self.pending[index]
                    return text
            while True:
                data = await self._next()
                msg = await self.messages.deserialize_message(data)
                if msg is not None and msg.sender == self.peer.identifier:
                    return await self._open(data, msg)
                if msg is not None and msg.sender == self.station:
                    if isinstance(await self._station_command(data), ReceiptCommand):
                        continue
                self._defer(data)

    async def _open(self, data, msg):
        if not msg.get("keys") and not msg.get("key"):
            raise MessageError("Expected an encrypted peer packet")
        return await self.messages.unpack(data, self.peer.identifier)
