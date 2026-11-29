"""Bounded local review suggestions; no merging, inference, or persistence of reports."""
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
import re

from mist.memory_types import MemoryItem, MemoryStatus, now

SCAN_LIMIT = 200
PAIR_LIMIT = 20
STOPWORDS = frozenset('a o as os e é de do da dos das em no na um uma eu meu minha que para por com'.split())


@dataclass(frozen=True)
class ReviewPair:
    left: MemoryItem
    right: MemoryItem
    reason: str


@dataclass(frozen=True)
class MemoryReview:
    scanned: int
    eligible: int
    scan_truncated: bool
    pairs_truncated: bool
    pairs: tuple[ReviewPair, ...]


def review_memories(store, project=None) -> MemoryReview:
    # One bounded snapshot; existing list operation audits metadata, not content.
    snapshot = store.list_items(project, limit=SCAN_LIMIT + 1)
    scanned = snapshot[:SCAN_LIMIT]
    stamp = datetime.fromisoformat(now())
    eligible = tuple(item for item in scanned if item.status in (MemoryStatus.ACTIVE, MemoryStatus.CANDIDATE)
                     and (item.candidate.expires_at is None
                          or datetime.fromisoformat(item.candidate.expires_at) > stamp))
    tokens = {item.id: frozenset(token.casefold() for token in re.findall(r'[^\W_]+', item.candidate.content)
                               if token.casefold() not in STOPWORDS) for item in eligible}
    pairs = []
    # Same scope and kind only: global/project facts never become a proposed merge.
    for left, right in combinations(eligible, 2):
        a, b = left.candidate, right.candidate
        if (a.project, a.kind) != (b.project, b.kind):
            continue
        if a.slot is not None and a.slot == b.slot:
            reason = 'same_slot_review'
        else:
            x, y = tokens[left.id], tokens[right.id]
            shared = len(x & y)
            if shared < 3 or shared / len(x | y) < 0.6:
                continue
            reason = 'lexical_overlap_review'
        pairs.append(ReviewPair(left, right, reason))
    # Slot review takes priority over weaker lexical overlap; UUIDs break ties.
    pairs.sort(key=lambda pair: (pair.reason != 'same_slot_review', str(pair.left.id), str(pair.right.id)))
    return MemoryReview(len(scanned), len(eligible), len(snapshot) > SCAN_LIMIT,
                        len(pairs) > PAIR_LIMIT, tuple(pairs[:PAIR_LIMIT]))
