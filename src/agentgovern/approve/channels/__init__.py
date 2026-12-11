"""Approval channels (6.16, 6.17; design/approve.md §14).

No eager imports (design/base.md §2.2): import the submodule you need.

* :mod:`agentgovern.approve.channels.base`: the ``Channel`` contract, the assurance table, the fake
  ``MemoryChannel`` and the channel conformance helper.
* :mod:`agentgovern.approve.channels.terminal`: the terminal channel, ``pending`` and the keyboard flow.
"""
