"""Explicit opt-in facade over one NEMOS store; no Mist runtime is started."""
from pathlib import Path
from uuid import UUID
from typing import Callable
from nemos.adapt import AdaptationLedger, EvaluationDataset
from nemos.consolidation import Consolidation
from nemos.contracts import StoreDiagnostics
from nemos.evaluation import EvaluationCase, EvaluationRun, evaluate_retrieval
from nemos.experience import ExperienceStore, Verifier, validate_verifiers
from nemos.export import ScopedExporter
from nemos.hybrid import HybridRecall, Profile
from nemos.ingestion import MemoryIngestor
from nemos.knowledge import KnowledgeGraph
from nemos.models import AccessGrant, Operation, Scope
from nemos.migration import SnapshotImporter
from nemos.packaging import ContextPackager
from nemos.recall import LexicalQuery, LexicalRecall
from nemos.semantic import EmbeddingProvider, SemanticRecall
from nemos.storage import SQLiteMemoryStore

API_VERSION = '1.3.0.dev0'


class Nemos:
    """One explicit local store and component views sharing its transaction boundary.

    `authorize` must be a trusted authentication/authorization boundary.
    An injected embedding provider must be trusted to stay local.
    """
    api_version = API_VERSION

    def __init__(self, directory: Path, *, authorize: Callable[[AccessGrant, Scope, Operation], bool],
                 admin: Callable[[str], bool] | None = None, embeddings: EmbeddingProvider | None = None,
                 holdouts: Callable[[UUID], EvaluationDataset] | None = None,
                 verifiers: dict[str, Verifier] | None = None, namespace: UUID | None = None, validate_existing=None):
        if holdouts is not None and not callable(holdouts):
            from nemos.contracts import ErrorCode, NemosError
            raise NemosError(ErrorCode.INVALID_INPUT)
        # Validate trusted verifier registry before opening the store.
        verifiers=validate_verifiers(verifiers)
        self.storage = SQLiteMemoryStore(directory, authorize=authorize, admin=admin, namespace=namespace, validate_existing=validate_existing)
        self.snapshot_importer = SnapshotImporter(self.storage)
        self.ingestion = MemoryIngestor(self.storage)
        self.lexical = LexicalRecall(self.storage)
        self.semantic = SemanticRecall(self.storage, embeddings)
        self.hybrid = HybridRecall(self.storage, embeddings)
        self.consolidation = Consolidation(self.storage)
        self.knowledge = KnowledgeGraph(self.storage)
        self.experiences = ExperienceStore(self.storage,verifiers=verifiers)
        self.exporter = ScopedExporter(self.storage)
        self.adapt = AdaptationLedger(self.storage, holdouts) if holdouts is not None else None

    def recall_adaptive(self, query: LexicalQuery):
        """Explicitly apply the currently authorized, versioned profile."""
        from nemos.contracts import ErrorCode, NemosError
        if self.adapt is None:raise NemosError(ErrorCode.INVALID_INPUT)
        config=self.adapt.current(query.scope,query.grant)
        return self.hybrid.recall(query,profile=config.profile)

    def evaluate(self, cases: tuple[EvaluationCase,...], *, dataset_id: UUID, baseline: Profile,
                 candidate: Profile, k: int, tokenizer: Callable[[str],int] | None = None,
                 token_budget: int | None = None) -> EvaluationRun:
        packager=self.context_packager(tokenizer) if tokenizer is not None else None
        return evaluate_retrieval(self.hybrid,cases,dataset_id=dataset_id,baseline=baseline,candidate=candidate,
                                  k=k,packager=packager,token_budget=token_budget)

    def context_packager(self, tokenizer: Callable[[str], int]) -> ContextPackager:
        return ContextPackager(self.hybrid, tokenizer)

    def diagnostics(self) -> StoreDiagnostics:
        """Return an administrator-authorized, content-free integrity summary."""
        return self.storage.diagnostics()

    def close(self) -> None:
        self.storage.close()

    def __enter__(self): return self
    def __exit__(self, *_): self.close()
