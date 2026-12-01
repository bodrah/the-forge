"""Dial-in render boxes — the Forge's side of the agent link.

A box anywhere on the internet runs the agent app, makes ONE outbound
connection to this server and holds it open. Its local ComfyUI is then
reachable through that connection, so every existing code path (dispatch,
model parity, previews, pulling the finished render) works unchanged.

Outbound is the whole trick: the box needs no open port, no port forward
and no SSH. The connection is encrypted by whatever carries it — TLS when
the agent dials an https/wss address, WireGuard when it dials a tailnet
address. On top of that the agent proves who it is with its own token.
"""
