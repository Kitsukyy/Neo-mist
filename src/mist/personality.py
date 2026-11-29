"""Expression policy and revisions inside the existing private identity profile.

No inference, memory capture, tools or authority are implemented here. The small
ordinal vocabulary is an application setting, never an assessment of a person.
"""
import hashlib
import json
from uuid import uuid4

from mist.authorization import Authorizer
from mist.errors import ErrorCode, MistError
from mist.identity_store import MAX_REVISIONS, digest, validated
from mist.output import strict_json
from mist.schemas import (EffectivePersonality, PersonalityAdjustment, PersonalityProfile,
                          PersonalityRuleDecision, PersonalityTraits)
from mist.tool_contracts import ToolPermission


RANK = {name: index for index, name in enumerate(('request', 'session', 'preference', 'context', 'configuration', 'baseline'))}
TRAITS = tuple(PersonalityTraits.model_fields)
LEVELS = ('restrained', 'balanced', 'marked')


def validate(profile):
    try:
        return PersonalityProfile.model_validate_json(profile.model_dump_json())
    except (ValueError, TypeError, AttributeError, UnicodeError):
        raise MistError(ErrorCode.IDENTITY_INVALID) from None


class PersonalityEngine:
    def __init__(self, identity, *, _recovery=False):
        self.identity = identity
        self.store = identity.store
        self.profile = validate(PersonalityProfile(traits=identity.personality.traits))
        if self.store is not None:
            with self.store.transaction():
                tables = {r[0] for r in self.store._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                required = {'personality_meta', 'personality_revisions', 'personality_head', 'personality_quarantined'}
                established = self.store._db.execute("SELECT 1 FROM events WHERE operation='personality_initialize'").fetchone()
                if not required.intersection(tables) and not established and not _recovery:
                    # Additive migration from Identity Core 0.6.48. Its schema,
                    # revisions and digests are preserved byte for byte.
                    db = self.store._db
                    db.execute('CREATE TABLE personality_meta(version INTEGER NOT NULL)')
                    db.execute('INSERT INTO personality_meta VALUES(1)')
                    db.execute('CREATE TABLE personality_revisions(revision INTEGER PRIMARY KEY,data TEXT NOT NULL,digest TEXT NOT NULL,previous TEXT NOT NULL)')
                    db.execute('CREATE TABLE personality_head(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,digest TEXT NOT NULL)')
                    db.execute('CREATE TABLE personality_quarantined(revision INTEGER PRIMARY KEY,data TEXT NOT NULL,digest TEXT NOT NULL,previous TEXT NOT NULL)')
                    self._append(self.profile, '', 'initialize')
                elif not required.issubset(tables) or not established:
                    raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
                versions = self.store._db.execute('SELECT version FROM personality_meta').fetchall()
                if len(versions) != 1 or versions[0][0] != 1:
                    raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
                if not _recovery:
                    self.profile = self._current()

    def _rows(self, until=None):
        return self.store._db.execute('SELECT * FROM personality_revisions WHERE (? IS NULL OR revision<=?) ORDER BY revision LIMIT ?',
                                       (until, until, MAX_REVISIONS + 1)).fetchall()

    def _chain(self, until=None):
        versions = self.store._db.execute('SELECT version FROM personality_meta').fetchall()
        if len(versions) != 1 or versions[0][0] != 1:
            raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
        rows = self._rows(until)
        if not rows or len(rows) > MAX_REVISIONS:
            raise ValueError('Invalid personality history')
        previous, profiles = '', []
        for row in rows:
            raw = row['data']
            if type(raw) is not str:
                raise ValueError('Non-text revision document')
            if len(raw.encode('utf-8')) > 4096:
                raise ValueError('Oversized personality')
            doc = strict_json(raw)
            if type(doc) is not dict or type(doc.get('version')) is not int or doc['version'] != 1:
                raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
            profile = validate(PersonalityProfile.model_validate_json(raw))
            checksum = hashlib.sha256(raw.encode('utf-8')).hexdigest()
            if row['revision'] != profile.revision or row['previous'] != previous or row['digest'] != checksum:
                raise ValueError('Damaged personality chain')
            if not self.store._db.execute("SELECT 1 FROM events WHERE revision=? AND digest=? AND operation IN ('personality_initialize','personality_update','personality_rollback','personality_reset','personality_recover')",
                                            (profile.revision, digest(profile))).fetchone():
                raise ValueError('Missing personality audit')
            profiles.append(profile)
            previous = checksum
        return profiles, previous

    def _current(self):
        profiles, checksum = self._chain()
        head = self.store._db.execute('SELECT revision,digest FROM personality_head WHERE id=1').fetchone()
        if head is None or tuple(head) != (profiles[-1].revision, checksum):
            raise ValueError('Invalid personality head')
        return profiles[-1]

    def refresh(self):
        if self.store is not None:
            with self.store.transaction():
                self.profile = self._current()
        else:
            self.profile = validate(self.profile)
        return self.profile

    def history(self):
        if self.store is None:
            return (self.profile,)
        with self.store.transaction():
            self._current()
            return tuple(self._chain()[0])

    def events(self):
        if self.store is None:
            return ()
        with self.store.transaction():
            return tuple(dict(r) for r in self.store._db.execute("SELECT * FROM events WHERE operation LIKE 'personality_%' ORDER BY seq"))

    def _event(self, operation, profile, reason='authorized'):
        if operation not in ('initialize', 'update', 'rollback', 'reset', 'recover', 'denied'):
            raise ValueError('Invalid operation')
        self.store._db.execute('INSERT INTO events(operation,revision,digest,reason) VALUES(?,?,?,?)',
            ('personality_' + operation, profile.revision, digest(profile), 'built_in' if operation == 'initialize' else reason))

    def _append(self, profile, previous, operation):
        profile = validate(profile)
        raw, checksum = profile.model_dump_json(), digest(profile)
        self.store._db.execute('INSERT INTO personality_revisions VALUES(?,?,?,?)', (profile.revision, raw, checksum, previous))
        self.store._db.execute('INSERT INTO personality_head VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,digest=excluded.digest', (profile.revision, checksum))
        self._event(operation, profile)
        return profile

    def _authorize(self, current, proposed, operation, authorizer, execution):
        permission = ToolPermission(call_id=uuid4(), name='personality_' + operation,
            capability='write', effects='external',
            arguments_json=json.dumps({'expected_revision': current.revision, 'proposed': proposed.model_dump(mode='json')}),
            preview='Alterar expressão persistente da Mist; não concede permissões.\n' + json.dumps(
                {'before': current.model_dump(mode='json'), 'after': proposed.model_dump(mode='json')}, ensure_ascii=False, indent=2))
        try:
            (authorizer or Authorizer()).require_tool(permission, execution)
        except MistError as exc:
            if exc.code is ErrorCode.AUTHORIZATION_DENIED:
                with self.store.transaction():
                    self._event('denied', current, 'authorization_denied')
            raise

    def change(self, *, expected_revision, authorizer, execution, traits=None, target=None, reset=False):
        if self.store is None:
            raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
        current = self.refresh()
        if type(expected_revision) is not int or expected_revision != current.revision:
            raise MistError(ErrorCode.IDENTITY_CONFLICT)
        if sum((traits is not None, target is not None, reset is True)) != 1 or type(reset) is not bool:
            raise MistError(ErrorCode.IDENTITY_INVALID)
        operation = 'reset' if reset else 'rollback' if target is not None else 'update'
        if target is not None:
            if type(target) is not int:
                raise MistError(ErrorCode.IDENTITY_INVALID)
            previous = next((p for p in self.history() if p.revision == target), None)
            if previous is None:
                raise MistError(ErrorCode.IDENTITY_INVALID)
            traits = previous.traits
        if reset:
            traits = PersonalityTraits()
        try:
            traits = PersonalityTraits.model_validate_json(traits.model_dump_json())
            proposed = validate(PersonalityProfile(revision=current.revision + 1, traits=traits))
        except (ValueError, TypeError, AttributeError):
            raise MistError(ErrorCode.IDENTITY_INVALID) from None
        self._authorize(current, proposed, operation, authorizer, execution)
        with self.store.transaction():
            if self._current() != current:
                raise MistError(ErrorCode.IDENTITY_CONFLICT)
            if len(self._rows()) >= MAX_REVISIONS:
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
            self.profile = self._append(proposed, self._chain()[1], operation)
        return self.profile

    def recover(self, revision, *, authorizer, execution):
        """Explicit recovery only; preserve bad tail and refuse future schemas."""
        if self.store is None or type(revision) is not int or revision < 1:
            raise MistError(ErrorCode.IDENTITY_INVALID)
        with self.store.transaction():
            profiles, checksum = self._chain(revision)
            if len(profiles) >= MAX_REVISIONS:
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
            target = profiles[-1]
            if target.revision != revision:
                raise MistError(ErrorCode.IDENTITY_INVALID)
            observed = [tuple(r) for r in self._rows()]
            if len(observed) > MAX_REVISIONS:
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
            for row in observed:
                try:
                    doc = strict_json(row[1])
                except (ValueError, TypeError, RecursionError):
                    continue
                if type(doc) is dict and type(doc.get('version')) is int and doc['version'] > 1:
                    raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
            maximum = max(self.store._db.execute('SELECT COALESCE(MAX(revision),0) FROM personality_' + table).fetchone()[0]
                          for table in ('revisions', 'quarantined'))
            proposed = validate(target.model_copy(update={'revision': maximum + 1}))
        self._authorize(target, proposed, 'recover', authorizer, execution)
        with self.store.transaction():
            if observed != [tuple(r) for r in self._rows()] or self._chain(revision)[0][-1] != target:
                raise MistError(ErrorCode.IDENTITY_CONFLICT)
            self.store._db.execute('INSERT OR REPLACE INTO personality_quarantined SELECT * FROM personality_revisions WHERE revision>?', (revision,))
            self.store._db.execute('DELETE FROM personality_revisions WHERE revision>?', (revision,))
            self.profile = self._append(proposed, checksum, 'recover')
        return self.profile

    def resolve(self, adjustments=(), *, output_protocol=False):
        """Pure deterministic policy. Context is a typed extension point only."""
        try:
            if type(adjustments) is not tuple or len(adjustments) > 64 or type(output_protocol) is not bool:
                raise ValueError('Invalid adjustments')
            adjustments = tuple(PersonalityAdjustment.model_validate_json(a.model_dump_json()) for a in adjustments)
            adjustments = tuple(sorted(adjustments, key=lambda a:(TRAITS.index(a.trait), RANK[a.source], LEVELS.index(a.value))))
            profile = validate(self.profile)
            validated(self.identity.snapshot)
            # Validate the authoritative identity/Constitution too, never accept
            # an alternate constitution from a personality adjustment.
            identity = self.identity.resolve()
        except (ValueError, TypeError, AttributeError):
            raise MistError(ErrorCode.IDENTITY_INVALID) from None
        values, sources, decisions = profile.traits.model_dump(), {}, []
        for trait in TRAITS:
            candidates = [a for a in adjustments if a.trait == trait]
            # Persisted configuration outranks a baseline adjustment.
            candidates.append(PersonalityAdjustment(source='configuration', trait=trait, value=values[trait]))
            best = min(RANK[a.source] for a in candidates)
            winners = [a for a in candidates if RANK[a.source] == best]
            source = winners[0].source
            if len({a.value for a in winners}) > 1:
                values[trait], source = getattr(PersonalityTraits(), trait), 'baseline'
                decisions.append(PersonalityRuleDecision(trait=trait, source=source, rule='ambiguous'))
            else:
                values[trait] = winners[0].value
                decisions.append(PersonalityRuleDecision(trait=trait, source=source, rule='selected'))
            sources[trait] = source
            for a in candidates:
                if RANK[a.source] > best and a.value != values[trait]:
                    decisions.append(PersonalityRuleDecision(trait=trait, source=a.source, rule='higher_priority'))
        def constrain(trait, ceiling, rule, floor=False):
            index, limit = LEVELS.index(values[trait]), LEVELS.index(ceiling)
            if (index < limit if floor else index > limit):
                values[trait] = ceiling
                decisions.append(PersonalityRuleDecision(trait=trait, source=sources[trait], rule=rule))
        constrain('independent_judgment', 'balanced', 'accuracy_floor', floor=True)
        if values['objectivity'] == 'marked':
            constrain('expressiveness', 'balanced', 'objective_expression')
            constrain('humor', 'restrained', 'objective_humor')
        if values['formality'] == 'marked':
            constrain('humor', 'balanced', 'formal_humor')
        if output_protocol:
            constrain('humor', 'restrained', 'output_protocol')
            constrain('expressiveness', 'restrained', 'output_protocol')
        return EffectivePersonality(revision=profile.revision, sha256=digest(profile), identity_sha256=identity.sha256,
            traits=PersonalityTraits(**values), decisions=tuple(decisions))

    @staticmethod
    def instructions(effective):
        # Controlled vocabulary, bounded size, no custom prose/instruction input.
        words = {'cordiality': ('respeitosa', 'cordial', 'acolhedora'),
                 'assertiveness': ('cautelosa', 'clara', 'firme'),
                 'curiosity': ('focada', 'atenta', 'investigativa'),
                 'objectivity': ('explicativa', 'equilibrada', 'objetiva'),
                 'expressiveness': ('sóbria', 'expressiva', 'vívida'),
                 'humor': ('sem humor', 'humor sutil', 'humor leve'),
                 'formality': ('informal', 'profissional', 'formal'),
                 'independent_judgment': ('crítica', 'crítica', 'criteriosa')}
        return 'Expressão: ' + ', '.join(words[t][LEVELS.index(getattr(effective.traits, t))] for t in TRAITS) + '. '
