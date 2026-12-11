"""The approval stage (0.1.0-M6, design/approve.md).

An ``ask`` decision becomes one approval request bound to the exact action, in one durable store, moving
through one state graph. No eager imports (design/base.md §2.2): import the submodule you need.

* :mod:`agentgovern.approve.contract`: the ``approval-request/1.0`` and ``resolution/1.0`` contracts, the
  stored record ``agentgovern.approval.v1``, trust and the ask-to-class mapping.
* :mod:`agentgovern.approve.bus`: the job bus, its in-process and spool drivers, and delivery.
"""
