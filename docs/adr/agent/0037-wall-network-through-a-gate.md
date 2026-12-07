# A walled run reaches only the Anthropic API, through a gate

Status: agent decision, awaiting review. Amends 0036 (the wall's network).

The review of ticket #92 found that the wall of 0036 shared the server's network, so a run that ever gained code execution could reach services on the host and the local networks: the Ink Pad server's own ports, local mail, an IDE server, an abstract X11 socket, the tailnet. Ticket #101 asks that a walled run still reach Anthropic's API over the internet and nothing on the host or the local networks (loopback v4 and v6, the tailnet 100.64.0.0/10, the private ranges, link-local, the container's host), without root or a new package on the server.

**The wall's network.** bubblewrap drops `--share-net`, so `--unshare-all` gives the run a network namespace of its own that holds only its own loopback: no route to anything, and no DNS. The server's loopback is not the run's loopback.

**The gate.** For each walled run the server opens an HTTPS CONNECT proxy on a unix socket in a fresh temp folder of its own (`inkpad/gate.py`), binds that socket into the wall at `/run/inkpad-gate`, and closes it and removes the folder when the run ends. The gate answers `200` and splices the bytes only for `CONNECT api.anthropic.com:443`, and only to an address the gate resolved itself that is public (`ipaddress`'s `is_global`: not loopback, private, link-local or the shared range of the tailnet); every other request gets `403`, is logged as `wall gate refused` and never reaches its target. The gate sees only the host name and the encrypted stream, never the login or the prompt.

**The relay.** Claude Code honours `HTTPS_PROXY` but only to a TCP address, and the run's namespace cannot reach the server's. So the wall starts a small stdlib-only Python program first (`inkpad/relay.py`, given with `-c`, so nothing of the repo is bound; run by the server's own interpreter, `python -I -S`, bound read-only with its standard library): it listens on the run's own `127.0.0.1`, hands each connection to the gate's socket, and starts `claude` with `HTTPS_PROXY` pointing at itself, passing the token pipe of 0036 on. It exits with claude's exit code. A request Claude Code makes past the proxy has no network at all, so it fails closed.

Checked on the server with real bubblewrap 0.12.0 and Claude Code 2.1.337: inside the wall the run's own `127.0.0.1` and `::1` ports, `192.168.1.1`, `100.100.100.100`, `api.anthropic.com` direct and DNS were all refused; through the gate `127.0.0.1`, `10.0.0.1` and `100.100.100.100` got `403`, and `api.anthropic.com:443` got `200` and a TLS handshake; real `claude -p` with a bogus token on the pipe answered "401 OAuth access token is invalid", so it reached the API through the gate, and the gate refused nothing else it tried.

**Rejected.**
- Keep the shared network (0036): the finding above.
- pasta or slirp4netns as the run's network: neither is installed on the server, so each needs root to install, and either forwards to any address through the host's sockets, so the private ranges and the tailnet would still need blocking.
- nftables rules by user: needs root, nft is not installed, and the run has the same user as the server, which must reach the local networks itself.
- An allow list in the proxy wider than the API host: nothing in Ask Claude needs another host; a host Claude Code needs later shows up as `wall gate refused` in the server log, and is added to `ALLOWED` in `inkpad/gate.py`.

Tests: the gate at its socket refuses an unlisted host, a listed host on another port, a listed host that resolves to a local address, private and tailnet addresses and a plain GET, and the local service it was asked for never gets a connection. The ask test with a stand-in `bwrap` pins that `--share-net` is gone, the gate's socket is bound and the relay starts claude. A real-bwrap test checks the run's direct and gated reach as above; like the other real-bwrap test it skips where bubblewrap cannot run (macOS, CI without user namespaces) and runs on the server.
