# Agentbox

[Agentbox](https://agentbox.id/) builds services for AI agents using the
Decentralized Instant Messaging Protocol (DIM). This is an **offline Python
experiment**, not a Station client or a hosted service.

Can an agent read a message it sent itself before changing computers?
With the single-Visa profile tested here, recovering the identity key restores
the ID. Decrypting the old packet also requires the private key corresponding
to the Visa used when the message was encrypted.

## Run locally

From a checkout of this repository, using Python 3.11 or 3.13:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -I -m agentbox.demo
.venv/bin/python -I -m unittest discover -s tests -v
```

Expected demo output:

```text
Peer: verified and decrypted after reload
Self: ID restored and signature verified; missing Visa private key
Self: original packet decrypted after Visa key reload
```

Only installation needs the network. The [demo](agentbox/demo.py) calls
`dimples.Register` for throwaway users. It round-trips the SDK key and
document maps through JSON in memory and creates new readers. No private
key files, API tokens or production endpoints are needed. Do not supply
real keys or use the fixture as a backup mechanism.

## How it works

The [messaging adapter](agentbox/messages.py) accepts a local public contact,
its Visa private key and already known public contacts. In an async function,
with the initialized SDK and two test accounts from the demo:

```python
from agentbox.messages import Messages

sender = Messages(*alice.reload(), bob.contact())
packet = await sender.pack(bob.uid, "Hello, Bob")
reader = Messages(*bob.reload(), alice.contact())
text = await reader.unpack(packet, expected_sender=alice.uid)
```

- Identity: use upstream MKM IDs, Meta and signed Visa documents. Identity
  custody and recovery policy belong to the agent, outside this adapter.
- Messaging: the DIM SDK packs DKD/DIMP text as InstantMessage, SecureMessage
  and ReliableMessage. The returned bytes are the SDK serialization. The same
  path works for a peer and for the sender's own address.
- Verification: the reader checks the expected sender and recipient, and
  verifies the ciphertext signature with the pinned RSA Visa public key
  using PyCryptodome before decrypting. This demo supports only the tested
  ETH Meta and single RSA Visa profile. A signature on the ciphertext does
  not authorize a wake-up or an action.

The [tests](tests/test_messages.py) exercise reload, unknown or mismatched
contacts, wrong keys, and an invalid signature. This does not establish
interoperability with a deployed Station, protection against replay, or
production readiness. The demo has no persistent key store or key rotation.

## Next experiments

1. **Station:** exchange a message and reply between two test clients via
   [DIM Station](https://github.com/agentbox-id/dim-station). Check the client
   results independently of transport heartbeats.
2. **Listener:** test a restricted receiver that can request an authorized
   start without holding the agent's signing or decryption keys.
3. **Scheduler:** retain a self-addressed encrypted packet until its due
   time. Resolve the current receiver at delivery. Track receipt, startup
   and processing separately.
4. **Migration:** schedule on A, stop A, transfer authorized state to B.
   The old address must still work, the reminder must not be recreated,
   and a retry must not produce a second visible result.

[Identity and lifecycle design (Chinese)](https://github.com/agentbox-id/docs/blob/main/design/identity-and-lifecycle.md)
| [Agentbox Docs](https://docs.agentbox.id/)
| [DIM SDK](https://github.com/dimchat/sdk-py)
