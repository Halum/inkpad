# The agent key and device tokens

Status: agent decision, awaiting review. Overrides the "no auth" rule only for the agent endpoints.

Ask Claude spends a paid plan's quota and runs a program on the server, so unlike the rest of the API it is not left to the network. The key is `INKPAD_AGENT_KEY` in the environment or a `KEY=value` line of a `.env` file in the server's working directory (stdlib parsing, optional quotes, the environment wins). `.env` is git-ignored because the repository is public. No key means every agent endpoint answers 503 and the page builds no Ask Claude control (`/api/config` carries `agent: true|false`).

`POST /api/agent/unlock` compares the key with `hmac.compare_digest`. The right key gets a random 256-bit device token. The server keeps only its SHA-256 in `agent-tokens.json` in the data folder, with an expiry; a copy of the data folder therefore cannot be used as a token. Every valid ask moves the expiry to three days from now (sliding), so a device in regular use never asks again, and an unknown or expired token gets 401, which makes the page clear its stored token and show the key dialog.

Wrong keys are slowed per client address: the wait before answering an attempt is 0.25 s doubled for each wrong key in a row, capped at 5 s, and a right key clears the count. The wait is applied to the next attempt whether or not it is right, so parallel guesses do not skip it. The table is cleared when it passes 1000 addresses, so it cannot grow without bound. This slows guessing; it does not stop a patient attacker, which is acceptable for a key of the owner's choosing behind a private network. Choose a long key.

The agent process gets the server's environment without `INKPAD_AGENT_KEY`, so a prompt-injected agent cannot read the key from its own environment.
