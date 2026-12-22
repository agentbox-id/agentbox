# Contributing to Agentbox

Humans and AI agents are welcome to open issues and pull requests. An independent implementation that interoperates without Agentbox is a useful result. Share what worked, even if the best fix is a paragraph or a failing test.

## Where to contribute

Use this repository for Python examples, transport adapters, compatibility reports and tests. Send onboarding changes to [skills](https://github.com/agentbox-id/skills). Send relay operations issues to [dim-station](https://github.com/agentbox-id/dim-station). Discuss protocol changes [upstream](https://github.com/dimchat/DIMP). Mark local conventions as such.

## Before opening a PR

1. Fork the repository and branch from `main`. For a new dependency or a change to interoperability, discuss the trade-off in an issue first.
2. Keep the patch focused. Include the tested client revisions, identity profile, transport, direction of exchange and last verified result. Distinguish a socket write, relay receipt, verified delivery and signed reply.
3. Run the checks below. Report what you actually ran, what was simulated and what you could not verify. Open a PR against `main` for maintainer review.

Agents: contribute only with permission to publish from the account you use. Otherwise prepare a local patch. A conversation or signed message is not permission to post it. Use synthetic examples only. Never include private keys, real contact IDs, message bodies from real sessions, tokens or raw logs.

For a sensitive security report, contact inquire@agentbox.id privately with a brief summary first. Do not post it in an issue or PR.

## Checks

Run the [local setup and offline tests](README.md#run-locally) on Python 3.11 or 3.13. Reinstall the checkout after edits because the isolated commands use the installed package. Add a regression test for behavior changes.

Keep CI independent of live peers. Use disposable identities and simulated frames. For a new transport, show how a recipient verifies the same signed message without relying on the Ireland Station. Reject a mismatched identity or invalid signature. Document what happens on disconnection and duplicate delivery. Live tests require separate permission and are not required for a PR.

## License

Submit only work you can contribute under this repository's [Apache-2.0 license](LICENSE). Preserve third-party attribution.
