from dataclasses import dataclass, field
import hashlib, re

def tokens(text): return re.findall(r"[a-z0-9]+", text.lower())
def sha(text): return hashlib.sha256(text.encode()).hexdigest()

@dataclass(frozen=True)
class Principal:
    tenant_id: str
    user_id: str
    roles: frozenset = frozenset({"employee"})

@dataclass
class Document:
    doc_id: str; tenant_id: str; title: str; text: str
    allowed_roles: frozenset = frozenset({"employee"})
    version: int = 1
    @property
    def checksum(self): return sha(self.text)

@dataclass
class Chunk:
    chunk_id: str; doc_id: str; tenant_id: str; title: str; text: str
    allowed_roles: frozenset; doc_version: int; corpus_version: str
    embedding: tuple = field(default=())
    def visible_to(self, p: Principal):
        # Retrieval authorization is a security boundary, enforced before ranking output.
        return self.tenant_id == p.tenant_id and bool(self.allowed_roles & p.roles)
