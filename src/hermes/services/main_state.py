"""O estado da branch padrão **agora**, para uma execução que pode ser antiga (ADR 0028).

``sha`` é o commit que a execução entrega; ``tip`` é a ponta da branch padrão quando o job de
entrega roda. Reexecução e execução lenta têm ``sha`` atrás de ``tip``: o que ela abre é calculado
de ``tip``, e o que um commit mais novo já mudou não é dela.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from hermes.adapters.git import GitError, GitRepo, GitTree
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.promotion import OVERLAY_ROOT, Origin, origin_path, parse_overlay_path
from hermes.domain.quarantine import Quarantine
from hermes.services.content import target_hashes
from hermes.services.overlays import digests_in
from hermes.services.snapshot import targets_at

__all__ = ["MainState", "content_hashes", "undelivered"]


def content_hashes(repo: GitRepo, rev: str, only: frozenset[str]) -> Mapping[str, str]:
    """Hash de conteúdo dos alvos ``only`` que existem na revisão; revisão ilegível = nenhum."""
    try:
        targets, graph, _ = targets_at(repo, rev)
        return target_hashes(repo, rev, targets, graph, only)
    except (GitError, ValueError):
        return {}


@dataclass(frozen=True)
class MainState:
    """A branch padrão vista por uma execução."""

    repo: GitRepo
    sha: str
    tip: str

    @property
    def tree(self) -> GitTree:
        """Arquivos da ponta."""
        return GitTree(self.repo, self.tip)

    @property
    def current(self) -> bool:
        """O commit da execução ainda é a ponta?"""
        return self.sha == self.tip

    def on_main(self) -> bool:
        """O commit está no histórico da branch padrão?"""
        return self.repo.is_ancestor(self.sha, self.tip)

    def at(self, sha: str) -> "MainState":
        """O mesmo estado para outro commit."""
        return replace(self, sha=sha)

    def newer(self, commit: str) -> bool:
        """``commit`` (SHA, curto ou não) vem depois do desta execução?"""
        try:
            full = self.repo.resolve(commit)
        except GitError:
            return False
        return full != self.sha and self.repo.is_ancestor(self.sha, full)

    def touched_after(self, env: str) -> str | None:
        """Commit mais novo, depois deste, que mexeu em overlay do ambiente."""
        spec = f":(glob){OVERLAY_ROOT}/*/overlays/{env}/**"
        return self.repo.last_change(f"{self.sha}..{self.tip}", spec)

    def overtaken(self, env: str) -> frozenset[str]:
        """Targets do ambiente que commits mais novos mudaram."""
        if self.current:
            return frozenset()
        changed = self.repo.changed_files(self.sha, self.tip)
        parsed = (parse_overlay_path(p) for p in changed)
        return frozenset(p[0] for p in parsed if p is not None and p[1] == env)

    def stale_content(self, targets: frozenset[str], built: str | None = None) -> frozenset[str]:
        """Targets cujo código na ponta não é mais o de ``built`` (padrão: o desta execução)."""
        commit = built or self.sha
        if commit == self.tip or not targets:
            return frozenset()
        then = content_hashes(self.repo, commit, targets)
        now = content_hashes(self.repo, self.tip, targets)
        return frozenset(t for t in targets if then.get(t) != now.get(t) or t not in now)


def _origin(tree: GitTree, target: str, env: str) -> Origin | None:
    path = origin_path(target, env)
    try:
        doc = load_yaml(tree.read(path) or "", path)
        return Origin.from_doc(doc) if isinstance(doc, dict) else None
    except (ContractError, KeyError, TypeError, ValueError):
        return None


def _reference(
    tree: GitTree, env: str, target: str, digest: str, quarantine: Quarantine
) -> list[str]:
    """Commits cujo conteúdo do target já está resolvido no ambiente: o do digest que roda lá e
    os dos builds rejeitados (entregar o mesmo conteúdo seria reintroduzi-los)."""
    origin = _origin(tree, target, env)
    if origin is None or origin.digest != digest:
        return []
    rejected = [r.built for r in quarantine.active if (r.env, r.target) == (env, target)]
    return [origin.commit, *(b for b in rejected if b)]


def undelivered(repo: GitRepo, rev: str, env: str, quarantine: Quarantine) -> dict[str, str]:
    """Target -> motivo, para cada target com imagem cujo conteúdo em ``rev`` não chegou a
    ``env``: o push que o mudou falhou, foi cancelado ou a promoção ainda não entrou.

    Compara o conteúdo do git, nunca etiqueta de registry. Overlay sem origem confiável fica de
    fora (estado desconhecido): só entra quando o próprio target muda.
    """
    tree = GitTree(repo, rev)
    targets, graph, files = targets_at(repo, rev)
    present = set(files)
    deployable = frozenset(t.id for t in targets if t.dockerfile in present)
    delivered = digests_in(tree, env)
    references: dict[str, list[str]] = {}
    pending = {t: f"ainda sem imagem em {env}" for t in deployable if t not in delivered}
    for target in deployable - set(pending):
        found = _reference(tree, env, target, delivered[target][1], quarantine)
        if found and repo.is_ancestor(found[0], rev):
            references[target] = found
    now = target_hashes(repo, rev, targets, graph, frozenset(references))
    cache: dict[str, Mapping[str, str]] = {}
    for target, commits in references.items():
        seen: set[str | None] = set()
        for commit in commits:
            if commit not in cache:
                cache[commit] = content_hashes(repo, commit, frozenset(references))
            seen.add(cache[commit].get(target))
        if now[target] not in seen:
            pending[target] = f"ainda não entregue em {env} (lá está o build {commits[0][:7]})"
    return dict(sorted(pending.items()))
