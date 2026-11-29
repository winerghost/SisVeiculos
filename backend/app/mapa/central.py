"""Proteções em volta do `ProvedorMapa` (uma instância por processo, thread-safe).

Ordem: cache -> trava do usuário (uma chamada em curso) -> vaga (recusa imediata) -> teto diário
-> disjuntor -> chamada com prazo TOTAL. A chamada roda num executor próprio: o prazo vale também
para DNS e conexão (que o timeout do httpx não soma), e a trava e a vaga só voltam quando a chamada
termina de verdade. A identidade do usuário só existe na trava: nunca no cache, no provedor nem em
log. Contadores em memória: a produção usa 1 worker, e reiniciar o processo zera o teto do dia.
O cache guarda texto buscado e coordenadas por até 10 min e é limpo ao desligar o recurso. Logs só
com tipos fixos.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any

from app.errors import ErroApi
from app.ia.circuito import Circuito
from app.mapa.provedores import ErroProvedorMapa, Lugar, Ponto, ProvedorMapa, Rota
from app.saudacao.servico import CacheTTL

log = logging.getLogger(__name__)

TIPOS = ("buscar", "reverter", "rota")
PRAZOS: dict[str, float] = {"buscar": 5.0, "reverter": 5.0, "rota": 8.0}
TETO_DIARIO_PADRAO = 1500
VAGAS = 3
TTL_CACHE_S = 600.0
MAX_CACHE = 128  # por tipo
CIRCUITO_FALHAS = 3
CIRCUITO_ABERTURA_S = 60.0
CASAS_ROTA, CASAS_REVERSO = 5, 4
# Falhas do provedor que contam no disjuntor; as demais dependem da entrada ou são internas.
FALHAS_DISJUNTOR = frozenset({"rede", "timeout", "http", "auth", "limite", "formato"})

MSG_RECUSADA = (
    "O serviço de mapa não aceitou esta consulta. Revise o texto ou os pontos escolhidos."
)
MSG_EM_CURSO = "Sua consulta anterior ainda está em andamento. Aguarde e tente novamente."
MSG_INDISPONIVEL = "O serviço de mapa está indisponível no momento. Tente novamente mais tarde."
MSG_OCUPADO = "O serviço de mapa está ocupado. Tente novamente em instantes."
MSG_SEM_ROTA = "Não foi possível traçar uma rota entre os pontos escolhidos."


class MapaIndisponivel(ErroApi):
    status, codigo = 503, "mapa_indisponivel"

    def __init__(self) -> None:
        super().__init__(MSG_INDISPONIVEL)


class MapaOcupado(ErroApi):
    status, codigo = 503, "mapa_ocupado"
    retry_after = 2

    def __init__(self) -> None:
        super().__init__(MSG_OCUPADO)


class RotaNaoEncontrada(ErroApi):
    status, codigo = 422, "rota_nao_encontrada"

    def __init__(self) -> None:
        super().__init__(MSG_SEM_ROTA)


class ConsultaRecusada(ErroApi):
    status, codigo = 422, "consulta_recusada"

    def __init__(self) -> None:
        super().__init__(MSG_RECUSADA)


class ConsultaEmCurso(ErroApi):
    status, codigo = 429, "consulta_em_curso"
    retry_after = 2

    def __init__(self) -> None:
        super().__init__(MSG_EM_CURSO)


def arredondar(p: Ponto, casas: int) -> Ponto:
    # + 0.0 normaliza o zero negativo (mesma chave de cache).
    return Ponto(round(p.latitude, casas) + 0.0, round(p.longitude, casas) + 0.0)


def _hoje() -> date:
    return datetime.now(UTC).date()


class CotaDiaria:
    """Teto global por tipo e por dia (UTC)."""

    def __init__(self, tetos: Mapping[str, int], hoje: Callable[[], date] = _hoje) -> None:
        self._tetos = dict(tetos)
        self._hoje = hoje
        self._lock = threading.Lock()
        self._dia = hoje()
        self._usados: dict[str, int] = {}

    def _virar_dia(self) -> None:
        dia = self._hoje()
        if dia != self._dia:
            self._dia, self._usados = dia, {}

    def consumir(self, tipo: str) -> bool:
        with self._lock:
            self._virar_dia()
            usados = self._usados.get(tipo, 0)
            if usados >= self._tetos.get(tipo, TETO_DIARIO_PADRAO):
                return False
            self._usados[tipo] = usados + 1
            return True

    def devolver(self, tipo: str) -> None:
        """Só quando a chamada não chegou a sair (disjuntor aberto ou falha do executor)."""
        with self._lock:
            self._virar_dia()
            self._usados[tipo] = max(0, self._usados.get(tipo, 0) - 1)


class _Chamada:
    """Estado de uma chamada: quem a executa, a devolução da vaga e o registro no disjuntor
    (cada um acontece no máximo uma vez)."""

    def __init__(self, liberar: Callable[[], None]) -> None:
        self._liberar = liberar
        self._lock = threading.Lock()
        self._assumida = self._devolvida = self._registrada = False

    def assumir(self) -> bool:
        """True só para o primeiro: o executor (roda) ou quem desistiu após falha no submit."""
        with self._lock:
            primeiro, self._assumida = not self._assumida, True
            return primeiro

    def devolver(self) -> None:
        with self._lock:
            primeiro, self._devolvida = not self._devolvida, True
        if primeiro:
            self._liberar()

    def registrar(self, acao: Callable[[], None]) -> None:
        with self._lock:
            primeiro, self._registrada = not self._registrada, True
        if primeiro:
            acao()


class CentralMapa:
    """`provedor=None`: servidor sem chave; toda chamada dá 503 e a flag não pode ser ligada."""

    def __init__(
        self,
        provedor: ProvedorMapa | None,
        *,
        tetos: Mapping[str, int] | None = None,
        vagas: int = VAGAS,
        prazos: Mapping[str, float] | None = None,
        relogio: Callable[[], float] = time.monotonic,
        hoje: Callable[[], date] = _hoje,
    ) -> None:
        self._provedor = provedor
        self._prazos = {**PRAZOS, **(prazos or {})}
        self._relogio = relogio
        self._vagas = threading.BoundedSemaphore(vagas)
        self._em_curso: set[str] = set()  # usuários com chamada em curso
        self._trava_usuarios = threading.Lock()
        # Threads criadas sob demanda; no máximo uma por vaga.
        self._executor = ThreadPoolExecutor(max_workers=vagas, thread_name_prefix="mapa")
        self._cota = CotaDiaria(tetos or {}, hoje)
        self._circuitos = {
            t: Circuito(CIRCUITO_FALHAS, CIRCUITO_ABERTURA_S, relogio) for t in TIPOS
        }
        self._caches = {t: CacheTTL(TTL_CACHE_S, relogio, MAX_CACHE) for t in TIPOS}

    @property
    def configurado(self) -> bool:
        return self._provedor is not None

    def limpar_cache(self) -> None:
        for cache in self._caches.values():
            cache.limpar()

    # -- operações (as chaves do cache nunca levam o usuário; ele só serve à trava) ------------
    def buscar(self, texto: str, limite: int, *, usuario: str | None = None) -> tuple[Lugar, ...]:
        return self._obter(
            "buscar",
            (texto.casefold(), limite),
            lambda p, prazo: p.buscar(texto, limite=limite, prazo=prazo),
            usuario,
        )

    def reverter(self, ponto: Ponto, *, usuario: str | None = None) -> str | None:
        alvo = arredondar(ponto, CASAS_REVERSO)
        return self._obter(
            "reverter", alvo, lambda p, prazo: p.reverter(alvo, prazo=prazo), usuario
        )

    def rota(self, origem: Ponto, destino: Ponto, *, usuario: str | None = None) -> Rota:
        a, b = arredondar(origem, CASAS_ROTA), arredondar(destino, CASAS_ROTA)
        return self._obter("rota", (a, b), lambda p, prazo: p.rota(a, b, prazo=prazo), usuario)

    # -- proteções ----------------------------------------------------------------------------
    def _obter(
        self,
        tipo: str,
        chave: Any,
        fn: Callable[[ProvedorMapa, float], Any],
        usuario: str | None,
    ) -> Any:
        provedor = self._provedor
        if provedor is None:
            raise MapaIndisponivel()
        prazo = self._prazos[tipo]
        # Falha levanta dentro de `_chamar`: erro nunca entra no cache.
        return self._caches[tipo].obter(
            chave, lambda: self._chamar(tipo, prazo, lambda: fn(provedor, prazo), usuario)
        )

    def _reservar(self, usuario: str | None) -> _Chamada:
        with self._trava_usuarios:
            if usuario is not None and usuario in self._em_curso:
                raise ConsultaEmCurso()
            if not self._vagas.acquire(blocking=False):
                raise MapaOcupado()
            if usuario is not None:
                self._em_curso.add(usuario)

        def liberar() -> None:
            with self._trava_usuarios:
                if usuario is not None:
                    self._em_curso.discard(usuario)
                self._vagas.release()

        return _Chamada(liberar)

    def _chamar(self, tipo: str, prazo: float, fn: Callable[[], Any], usuario: str | None) -> Any:
        chamada = self._reservar(usuario)
        circuito = self._circuitos[tipo]
        entregue = False
        try:
            if not self._cota.consumir(tipo):
                log.warning("mapa_teto_diario operacao=%s", tipo)
                raise MapaIndisponivel()
            if not circuito.permite():
                self._cota.devolver(tipo)
                raise MapaIndisponivel()
            try:
                futuro = self._executor.submit(self._executar, tipo, prazo, fn, chamada)
            except Exception:
                # O item pode ter entrado na fila antes da falha: se uma thread já o pegou, quem
                # devolve é ela; senão, fica marcado como assumido e nunca vai ao provedor.
                if chamada.assumir():
                    chamada.registrar(circuito.desistir)
                    self._cota.devolver(tipo)
                else:
                    entregue = True
                log.warning("mapa_falha operacao=%s motivo=executor", tipo)
                raise MapaIndisponivel() from None
            entregue = True  # daqui em diante quem devolve a vaga é `_executar`
        finally:
            if not entregue:
                chamada.devolver()
        try:
            return futuro.result(timeout=prazo)
        except TimeoutError:
            # Conta já, sem esperar a chamada lenta terminar (que não conta de novo).
            chamada.registrar(circuito.falha)
            motivo = "timeout"
        except ErroProvedorMapa as e:
            if e.tipo == "sem_rota":
                raise RotaNaoEncontrada() from None
            if e.tipo == "recusada":
                raise ConsultaRecusada() from None
            motivo = e.tipo
        log.warning("mapa_falha operacao=%s motivo=%s", tipo, motivo)
        raise MapaIndisponivel()

    def _executar(self, tipo: str, prazo: float, fn: Callable[[], Any], chamada: _Chamada) -> Any:
        if not chamada.assumir():  # o submit falhou e o chamador já desistiu
            return None
        circuito = self._circuitos[tipo]
        inicio = self._relogio()
        try:
            resultado = fn()
        except ErroProvedorMapa as e:
            if e.tipo in FALHAS_DISJUNTOR:
                chamada.registrar(circuito.falha)
            elif e.tipo == "sem_rota":  # o serviço respondeu
                chamada.registrar(circuito.sucesso)
            else:
                chamada.registrar(circuito.desistir)
            raise
        except Exception:
            chamada.registrar(circuito.desistir)
            raise ErroProvedorMapa("interno") from None
        else:
            # Respondeu tarde: o chamador já desistiu (e em geral já registrou a falha).
            tarde = self._relogio() - inicio > prazo
            chamada.registrar(circuito.falha if tarde else circuito.sucesso)
            return resultado
        finally:
            chamada.devolver()
