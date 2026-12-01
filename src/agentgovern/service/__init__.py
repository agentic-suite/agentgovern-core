"""Per-user processes and owner-only sockets (design base section 3, D-18).

Modules: ``socket`` (runtime dir, framing, server, client), ``daemon``, ``credentials`` and
``supervisor`` (entry points). The supervisor has no dependency on the daemon.
"""
