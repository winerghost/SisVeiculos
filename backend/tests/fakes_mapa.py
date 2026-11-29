"""Provedor de mapa falso (sem rede) para os testes."""

from __future__ import annotations

import threading
from typing import Any

from app.mapa.provedores import Endereco, Lugar, Ponto, Rota

# Polyline de exemplo da documentação do formato (3 pontos, 5 casas).
GEOMETRIA = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"


class ProvedorMapaFalso:
    nome = "falso"

    def __init__(self) -> None:
        self.chamadas: list[tuple[Any, ...]] = []
        self.erro: Exception | None = None
        self.segurar: threading.Event | None = None  # bloqueia a chamada até o set()
        self.entrou = threading.Semaphore(0)
        self.lugares: tuple[Lugar, ...] = (Lugar("Fórum de Palmas", Ponto(-10.18, -48.33)),)
        self.endereco: Endereco | None = Endereco("Alameda 5", "Quadra 103 Sul", "Palmas")
        self.resposta_rota = Rota(12_345, 1_500, GEOMETRIA)

    def _chamar(self, *chamada: Any) -> None:
        self.chamadas.append(chamada)
        self.entrou.release()
        if self.segurar is not None:
            self.segurar.wait(10)
        if self.erro is not None:
            raise self.erro

    def buscar(
        self, texto: str, *, limite: int, prazo: float, foco: Ponto | None = None
    ) -> tuple[Lugar, ...]:
        self._chamar("buscar", texto, limite, prazo, foco)
        return self.lugares

    def reverter(self, ponto: Ponto, *, prazo: float) -> Endereco | None:
        self._chamar("reverter", ponto, prazo)
        return self.endereco

    def rota(self, origem: Ponto, destino: Ponto, *, prazo: float) -> Rota:
        self._chamar("rota", origem, destino, prazo)
        return self.resposta_rota
