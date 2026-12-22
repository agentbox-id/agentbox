"""DIM text messages, using a single Visa per test identity."""

from dataclasses import dataclass

from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from dimap import SymmetricAlgorithms
from dimax.protocol import TextContent, Visa
from dimples import DocumentUtils
from dimples.common.compat import LibraryLoader
from dimples.common.compat.compressor import CompatibleCompressor
from dimsdk import ID, EntityType, Envelope, InstantMessage, Meta, PrivateKey, SymmetricKey
from dimsdk.core.transformer import Transformer
from dimsdk.mkm.user import BaseUser, UserDataSource
from dimsdk.msg import InstantMessagePacker, ReliableMessagePacker, SecureMessagePacker


_loader = LibraryLoader()


def initialize() -> None:
    """Register the upstream DIM codecs once, before loading any DIM objects."""
    _loader.run()


class MessageError(ValueError):
    """A messaging operation failed."""


class MissingVisaKey(MessageError):
    """The public Visa alone cannot decrypt a packet."""


@dataclass(frozen=True)
class Contact:
    identifier: ID
    meta: Meta
    visa: Visa

    def validate(self) -> None:
        if (self.meta is None or self.meta.public_key is None
                or self.meta.public_key.algorithm != "ECC"
                or not self.meta.is_valid or self.meta.generate_id(self.identifier.type) != self.identifier):
            raise MessageError("Meta does not match the expected user ID")
        if (not isinstance(self.visa, Visa)
                or DocumentUtils.get_document_id(document=self.visa) != self.identifier
                or not self.visa.verify(public_key=self.meta.public_key)
                or self.visa.public_key is None or self.visa.public_key.algorithm != "RSA"):
            raise MessageError("Invalid Visa for this contact")


class _Accounts(UserDataSource):
    """DIM delegate: look up public contacts, but only use the local Visa key."""

    def __init__(self, local: Contact, key: PrivateKey | None, peers: tuple[Contact, ...]):
        self.local = local.identifier
        self.key = key
        self.contacts = {}
        for contact in (local, *peers):
            contact.validate()
            if contact.identifier in self.contacts:
                raise MessageError("Duplicate contact")
            self.contacts[contact.identifier] = contact
        if key is not None and key.public_key.data.to_bytes() != local.visa.public_key.data.to_bytes():
            raise MessageError("The supplied key does not match the local Visa")

    async def get_user(self, identifier):
        if identifier not in self.contacts:
            raise MessageError("Unknown contact")
        user = BaseUser(identifier)
        user.data_source = self
        return user

    async def get_documents(self, identifier):
        return [self.contacts[identifier].visa]

    async def get_meta(self, identifier):
        return self.contacts[identifier].meta

    async def get_contacts(self, identifier):
        return []

    async def private_key_for_visa_signature(self, identifier):
        # Issuing credentials is outside the messaging adapter.
        return None

    async def private_key_for_signature(self, identifier):
        return self.key if identifier == self.local else None

    async def private_keys_for_decryption(self, identifier):
        return [self.key] if identifier == self.local and self.key is not None else []


class Messages(Transformer):
    """Pack and open upstream ReliableMessage bytes. No transport or scheduling."""

    def __init__(self, local: Contact, visa_key: PrivateKey | None, *peers: Contact):
        self._accounts = _Accounts(local, visa_key, peers)
        self._codec = CompatibleCompressor()

    @property
    def facebook(self):
        return self._accounts

    @property
    def compressor(self):
        return self._codec

    async def verify_data_signature(self, data, signature, msg):
        # The Station signs with its Meta key; the two known clients use Visa keys.
        peer = self._accounts.contacts.get(msg.sender)
        if peer is None:
            return False
        station = msg.sender.type == EntityType.STATION
        public = peer.meta.public_key if station else peer.visa.public_key
        if station and public.algorithm == "ECC":
            return public.verify(data=data, signature=signature)
        try:
            key = RSA.import_key(public.data.to_bytes())
            pkcs1_15.new(key).verify(SHA256.new(data), signature)
        except (ValueError, TypeError, IndexError):
            return False
        return True

    async def pack(self, receiver: ID, text: str) -> bytes:
        if self._accounts.key is None:
            raise MissingVisaKey("A local signing key is required")
        if receiver not in self._accounts.contacts:
            raise MessageError("Unknown recipient")
        head = Envelope.create(self._accounts.local, receiver)
        instant = InstantMessage.create(head, TextContent.create(text))
        password = SymmetricKey.generate(algorithm=SymmetricAlgorithms.AES)
        return await self._seal(instant, password)

    async def _seal(self, instant, password):
        secure = await InstantMessagePacker(self).encrypt_message(instant, password)
        if secure is None:
            raise MessageError("Encryption failed")
        secure.envelope.type = instant.content.type
        reliable = await SecureMessagePacker(self).sign_message(secure)
        if reliable is None:
            raise MessageError("Signing failed")
        return await self.serialize_message(reliable)

    async def verify(self, packet: bytes, expected_sender: ID):
        msg = await self.deserialize_message(packet)
        if msg is None or msg.sender != expected_sender or msg.receiver != self._accounts.local:
            raise MessageError("Unexpected sender or recipient")
        secure = await ReliableMessagePacker(self).verify_message(msg)
        if secure is None:
            raise MessageError("Invalid message signature")
        return secure

    async def unpack(self, packet: bytes, expected_sender: ID) -> str:
        secure = await self.verify(packet, expected_sender)
        if self._accounts.key is None:
            raise MissingVisaKey("The original Visa decryption key is required")
        try:
            instant = await SecureMessagePacker(self).decrypt_message(secure, self._accounts.local)
        except ValueError:
            raise MessageError("Decryption failed") from None
        if instant is None or not isinstance(instant.content, TextContent):
            raise MessageError("Expected DIM text content")
        return instant.content.text
