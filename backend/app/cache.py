"""Cache em memória com validade curta. Módulo sem dependências do app, para não criar ciclos."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any


class CacheTTL:
    """Cache em memória (por processo) com validade curta, para aliviar o banco.

    Guarda o gate da IA, as frases aprovadas, textos de resumo e, no trajeto no mapa, o texto
    buscado e coordenadas (sem identificar o usuário): só em memória e por tempo curto. A cada
    leitura ou gravação poda as entradas vencidas e, se passar de `max_entradas`, descarta as mais
    antigas. Sem acesso, a entrada vencida fica na memória, mas nunca é devolvida. Escritas do
    admin limpam o cache do processo (inclusive o que ainda estava carregando); os demais processos
    convergem em até `ttl` segundos.
    """

    def __init__(
        self,
        ttl: float = 45.0,
        relogio: Callable[[], float] = time.monotonic,
        max_entradas: int = 512,
    ) -> None:
        self.ttl = ttl
        self.max_entradas = max_entradas
        self._relogio = relogio
        self._dados: dict[Any, tuple[float, Any]] = {}  # ordem de inserção = ordem de gravação
        self._geracao = 0  # muda a cada `limpar`
        self._trava = threading.Lock()

    def __len__(self) -> int:
        return len(self._dados)

    def obter(self, chave: Any, carregar: Callable[[], Any]) -> Any:
        agora = self._relogio()
        with self._trava:
            self._podar(agora)
            hit = self._dados.get(chave)
            if hit is not None:
                return hit[1]
            geracao = self._geracao
        valor = carregar()  # fora da trava: o banco pode demorar
        with self._trava:
            if geracao == self._geracao:  # limpo durante a carga: não volta para o cache
                self._gravar(chave, agora, valor)
        return valor

    def _podar(self, agora: float) -> None:
        for k in [k for k, (t, _) in self._dados.items() if agora - t >= self.ttl]:
            del self._dados[k]

    def _gravar(self, chave: Any, agora: float, valor: Any) -> None:
        self._podar(agora)
        self._dados.pop(chave, None)  # regravar move a chave para o fim (mais recente)
        self._dados[chave] = (agora, valor)
        while len(self._dados) > self.max_entradas:
            del self._dados[next(iter(self._dados))]

    def limpar(self) -> None:
        with self._trava:
            self._geracao += 1
            self._dados.clear()
