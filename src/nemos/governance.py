"""Explicit scope consent and retention commands; no background erasure."""
from pydantic import AwareDatetime, Field, model_validator
from nemos.models import AccessGrant, Model, Operation, RecordRef, Scope


class ConsentCommand(Model):
    scope: Scope
    grant: AccessGrant
    destination: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    allowed: bool = Field(strict=True)
    expected_revision: int = Field(ge=0, strict=True)
    at: AwareDatetime

    @model_validator(mode='after')
    def scope_and_operation(self):
        if self.grant.scope!=self.scope or Operation.GOVERN not in self.grant.operations:
            raise ValueError('scope or operation denied')
        return self


class RetentionCommand(Model):
    target: RecordRef
    grant: AccessGrant
    purge_after: AwareDatetime
    at: AwareDatetime

    @model_validator(mode='after')
    def scope_and_operation(self):
        if self.grant.scope!=self.target.scope or not {Operation.GOVERN,Operation.DELETE} <= self.grant.operations:
            raise ValueError('scope or operation denied')
        if self.purge_after < self.at: raise ValueError('retention precedes authorization')
        return self


class DisclosureQuery(Model):
    target: RecordRef
    grant: AccessGrant
    destination: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    at: AwareDatetime

    @model_validator(mode='after')
    def scope_and_operation(self):
        if self.grant.scope!=self.target.scope or Operation.READ not in self.grant.operations:
            raise ValueError('scope or operation denied')
        return self
