"""Release-managed CMS applicability evidence.

A regulatory reviewer must verify and approve the official source before adding
an entry. The August batching notice and November dispute-form rollout do not
announce the open negotiation capability.
"""

from .schemas import RegulatoryAnnouncement

OPEN_NEGOTIATION_ANNOUNCEMENT: RegulatoryAnnouncement | None = None
