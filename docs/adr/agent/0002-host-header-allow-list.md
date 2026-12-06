# Host header allow-list against DNS rebinding

Status: agent decision, awaiting review

The server has no login; the network is the lock. The ticket 01 review showed a web page in the iPad's browser could rebind its own hostname to the LAN address and then call the API same-origin, wiping ink. Requests are refused (421) unless Host is an IP literal, localhost, the machine hostname (plus .local) or listed in INKPAD_ALLOWED_HOSTS. The homelab move must add its Tailscale name to INKPAD_ALLOWED_HOSTS.

Amended by 0032: the site is now behind a member login; the Host allow-list still applies, behind it.
