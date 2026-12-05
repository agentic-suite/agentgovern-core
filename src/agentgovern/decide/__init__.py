"""Decide: the policy engine behind the one decision seam (design/decide.md; design/intake.md §7.4).

``engine.default_decider`` gives the engine of a store. No module here is imported eagerly, and only
``decide/cedar.py`` imports the Cedar binding, on first use.
"""
