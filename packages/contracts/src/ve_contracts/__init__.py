"""Versioned contracts shared across Video Engines services and workers.

The JSON Schema files in ``ve_contracts/schemas/``, loaded through
``ve_contracts.registry``, are canonical (decision D5 in
docs/decisions/mvp-implementation-stack.md). The Pydantic models in
``ve_contracts.models`` validate the same contracts at runtime; the contract
tests keep both in agreement.
"""
