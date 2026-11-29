"""Interface `ProvedorMapa` e adaptador do OpenRouteService (HeiGIT) sobre httpx.

- URL base FIXA no código (anti-SSRF): o ambiente só escolhe o NOME do provedor na allowlist.
- Sem redirecionamento, sem proxies do ambiente (`trust_env=False`), resposta limitada em bytes.
- Ao provedor vão só o texto buscado e as coordenadas: nunca nome, id de requisição ou IP.
- Nada aqui é logado: falhas viram `ErroProvedorMapa(tipo)`, com um tipo fixo, sem texto do
  provedor (que poderia ecoar a consulta ou as coordenadas).
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.services.validacao import limpar_texto

URL_BASE_ORS = "https://api.heigit.org"
URL_BUSCA = f"{URL_BASE_ORS}/pelias/v1/search"
URL_REVERSO = f"{URL_BASE_ORS}/pelias/v1/reverse"
URL_ROTA = f"{URL_BASE_ORS}/openrouteservice/v2/directions/driving-car"

MAX_ROTULO = 150
MAX_BYTES_RESPOSTA = 512 * 1024
MAX_CHARS_GEOMETRIA = 100_000
MAX_DISTANCIA_M = 5_000_000  # sanidade da resposta; a regra de negócio é menor (services/mapa.py)
MAX_DURACAO_S = 7 * 24 * 3600
# Erros de roteamento causados pelos pontos escolhidos (não são falha do serviço):
# 2004 acima do limite do servidor, 2009 rota não encontrada, 2010 ponto longe de uma via.
CODIGOS_SEM_ROTA = frozenset({2004, 2009, 2010})
STATUS_RECUSADA = frozenset({400, 404, 422})
CONNECT_S = 2.0


class ErroProvedorMapa(Exception):  # noqa: N818
    """`tipo` é um de: timeout, rede, auth, limite, http (5xx), formato (resposta 200 inválida),
    recusada (400/404/422: depende da entrada), sem_rota, status (outro código) e interno."""

    def __init__(self, tipo: str) -> None:
        super().__init__(tipo)
        self.tipo = tipo


@dataclass(frozen=True)
class Ponto:
    latitude: float = field(repr=False)
    longitude: float = field(repr=False)


@dataclass(frozen=True)
class Lugar:
    rotulo: str = field(repr=False)
    ponto: Ponto = field(repr=False)


@dataclass(frozen=True)
class Endereco:
    """Endereço do reverso, só com campos estruturados: nunca o número do imóvel nem o nome de
    estabelecimento. Número que faz parte do nome da via ou do bairro (ex.: Quadra 104 Sul) fica."""

    rua: str | None = field(default=None, repr=False)
    bairro: str | None = field(default=None, repr=False)
    cidade: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Rota:
    distancia_m: int
    duracao_s: int
    geometria: str = field(repr=False)  # polyline codificada (5 casas), sem elevação


class ProvedorMapa(Protocol):
    """Toda falha vira `ErroProvedorMapa`. `prazo` em segundos."""

    nome: str

    def buscar(
        self, texto: str, *, limite: int, prazo: float, foco: Ponto | None = None
    ) -> tuple[Lugar, ...]: ...

    def reverter(self, ponto: Ponto, *, prazo: float) -> Endereco | None: ...

    def rota(self, origem: Ponto, destino: Ponto, *, prazo: float) -> Rota: ...


# -- validação da resposta ------------------------------------------------------------------
def numero(valor: Any) -> float | None:
    """Número finito (bool não vale) ou None."""
    if isinstance(valor, bool) or not isinstance(valor, int | float):
        return None
    try:
        n = float(valor)
    except OverflowError:
        return None
    return n if math.isfinite(n) else None


def criar_ponto(latitude: Any, longitude: Any) -> Ponto | None:
    lat, lon = numero(latitude), numero(longitude)
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return Ponto(lat, lon)


def limpar_rotulo(valor: Any) -> str | None:
    """Rótulo em uma linha, sem controles nem '<'/'>', com tamanho limitado; None se vazio."""
    if not isinstance(valor, str):
        return None
    texto = limpar_texto(" ".join(valor[: MAX_ROTULO * 8].split())).translate(_MENOS)
    texto = " ".join(texto.replace("<", "").replace(">", "").split())
    return texto[:MAX_ROTULO].rstrip() or None


# Sinais Unicode de menos viram hífen (o travessão de nomes fica).
_MENOS = str.maketrans({"−": "-", "﹣": "-", "－": "-"})

# Espelha os CHECKs de rótulo de `requisicoes_trajetos` (mudou um, mude o outro). Nenhuma
# alternativa depende do sinal, então o menos (ASCII ou Unicode) não muda o resultado.
_COORDENADAS = re.compile(
    r"\d[.,]\d{3,}.*\d[.,]\d{3,}"  # dois decimais com 3+ casas, com qualquer coisa entre eles
    r"|\d[.,]\d+\s*(?:[°º˚]|graus?)"  # decimal seguido de grau
    r"|\d{1,3}\s*[°º˚]\s*\d{1,2}\s*['’′]"  # graus e minutos
    r"|://|www[.]|geo:[-+]?\d|[a-z0-9][.](?:com|br|org|net|app|co|gl|link)[/?]",  # URL
    re.IGNORECASE | re.DOTALL,
)


def tem_coordenadas(texto: str) -> bool:
    """Coordenadas ou URL (link de mapa costuma levar as coordenadas)."""
    return _COORDENADAS.search(texto.translate(_MENOS)) is not None


def geometria_valida(geometria: Any) -> bool:
    """Decodifica a polyline (5 casas): ao menos 2 pontos, todos dentro das faixas."""
    if not isinstance(geometria, str) or not 4 <= len(geometria) <= MAX_CHARS_GEOMETRIA:
        return False
    acumulado = [0, 0]  # latitude, longitude
    eixo = valor = desloc = pontos = 0
    for c in geometria:
        b = ord(c) - 63
        if not 0 <= b <= 63 or desloc > 30:
            return False
        valor |= (b & 0x1F) << desloc
        desloc += 5
        if b >= 0x20:
            continue
        acumulado[eixo] += ~(valor >> 1) if valor & 1 else valor >> 1
        if abs(acumulado[eixo]) > (9_000_000, 18_000_000)[eixo]:
            return False
        pontos += eixo
        eixo, valor, desloc = 1 - eixo, 0, 0
    return eixo == 0 and desloc == 0 and pontos >= 2


def _constante_proibida(_nome: str) -> Any:
    raise ValueError("constante")


def _ler_json(bruto: bytes) -> dict[str, Any]:
    try:
        dados = json.loads(bruto, parse_constant=_constante_proibida)
    except (ValueError, RecursionError):
        raise ErroProvedorMapa("formato") from None
    if not isinstance(dados, dict):
        raise ErroProvedorMapa("formato")
    return dados


# -- OpenRouteService -----------------------------------------------------------------------
def cabecalho_autorizacao(chave: str) -> dict[str, str]:
    """PENDENTE: formato do cabeçalho não confirmado no host novo (chave pura x prefixo)."""
    return {"Authorization": chave}


class ProvedorOpenRouteService:
    nome = "openrouteservice"

    def __init__(
        self, chave: str, foco: Ponto | None = None, cliente: httpx.Client | None = None
    ) -> None:
        # httpx registra a URL em INFO, e a busca leva o texto e o ponto na query do provedor.
        for nome in ("httpx", "httpcore"):
            logging.getLogger(nome).setLevel(logging.WARNING)
        self._chave = chave
        self._foco = foco
        self._cliente = cliente or httpx.Client(follow_redirects=False, trust_env=False)

    def __repr__(self) -> str:  # nunca expõe a chave
        return "ProvedorOpenRouteService()"

    def buscar(
        self, texto: str, *, limite: int, prazo: float, foco: Ponto | None = None
    ) -> tuple[Lugar, ...]:
        params: dict[str, str] = {"text": texto, "boundary.country": "BR", "size": str(limite)}
        foco = foco or self._foco  # sem foco na consulta: a sede, se configurada
        if foco is not None:
            params["focus.point.lat"] = str(foco.latitude)
            params["focus.point.lon"] = str(foco.longitude)
        return self._lugares(self._enviar("GET", URL_BUSCA, prazo, params=params))[:limite]

    def reverter(self, ponto: Ponto, *, prazo: float) -> Endereco | None:
        params = {
            "point.lat": str(ponto.latitude),
            "point.lon": str(ponto.longitude),
            "boundary.country": "BR",
            "size": "1",
        }
        itens = self._itens(self._enviar("GET", URL_REVERSO, prazo, params=params))
        props = itens[0].get("properties") if itens and isinstance(itens[0], dict) else None
        if not isinstance(props, dict):
            return None

        def campo(*nomes: str) -> str | None:
            return next((r for r in (limpar_rotulo(props.get(n)) for n in nomes) if r), None)

        # `name` só vale na camada de vias: nas demais é endereço com número ou estabelecimento.
        # `label` e `housenumber` nunca são lidos (D4).
        rua = campo("street") or (campo("name") if props.get("layer") == "street" else None)
        endereco = Endereco(
            rua, campo("neighbourhood", "borough"), campo("locality", "localadmin", "county")
        )
        return None if endereco == Endereco() else endereco

    def rota(self, origem: Ponto, destino: Ponto, *, prazo: float) -> Rota:
        corpo = {
            "coordinates": [
                [origem.longitude, origem.latitude],
                [destino.longitude, destino.latitude],
            ],
            "instructions": False,
            "elevation": False,
            "units": "m",
        }
        dados = self._enviar("POST", URL_ROTA, prazo, corpo=corpo)
        try:
            rota = dados["routes"][0]
            resumo, geometria = rota["summary"], rota.get("geometry")
            # Pontos na mesma posição da via: resumo vazio ou distância 0 (depende da entrada).
            if resumo == {}:
                raise ErroProvedorMapa("sem_rota")
            distancia = numero(resumo["distance"])
            if distancia is not None and distancia >= 0 and round(distancia) == 0:
                raise ErroProvedorMapa("sem_rota")
            duracao = numero(resumo["duration"])
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ErroProvedorMapa("formato") from None
        if (
            distancia is None
            or duracao is None
            or not 0 <= distancia <= MAX_DISTANCIA_M
            or not 0 <= duracao <= MAX_DURACAO_S
            or not geometria_valida(geometria)
        ):
            raise ErroProvedorMapa("formato")
        return Rota(round(distancia), round(duracao), geometria)

    @staticmethod
    def _itens(dados: dict[str, Any]) -> list[Any]:
        itens = dados.get("features")
        if not isinstance(itens, list):
            raise ErroProvedorMapa("formato")
        return itens[:50]

    def _lugares(self, dados: dict[str, Any]) -> tuple[Lugar, ...]:
        lugares: list[Lugar] = []
        for item in self._itens(dados):
            try:
                lon, lat = item["geometry"]["coordinates"][:2]
                rotulo = limpar_rotulo(item["properties"]["label"])
            except (KeyError, TypeError, ValueError):
                continue  # item malformado é descartado, sem derrubar os demais
            ponto = criar_ponto(lat, lon)
            if ponto is not None and rotulo is not None:
                lugares.append(Lugar(rotulo, ponto))
        return tuple(lugares)

    def _enviar(
        self,
        metodo: str,
        url: str,
        prazo: float,
        *,
        params: dict[str, str] | None = None,
        corpo: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        limite = time.monotonic() + prazo
        cabecalhos = {
            **cabecalho_autorizacao(self._chave),
            "Accept": "application/json",
            "Accept-Encoding": "identity",  # sem compressão: o teto de bytes vale de fato
        }
        try:
            with self._cliente.stream(
                metodo,
                url,
                headers=cabecalhos,
                params=params,
                json=corpo,
                timeout=httpx.Timeout(prazo, connect=min(CONNECT_S, prazo)),
                follow_redirects=False,
            ) as resp:
                status = resp.status_code
                if status in {401, 403}:
                    raise ErroProvedorMapa("auth")
                if status == 429:
                    raise ErroProvedorMapa("limite")
                talvez_sem_rota = url == URL_ROTA and status in {400, 404}
                if status != 200 and not talvez_sem_rota:
                    if status >= 500:
                        raise ErroProvedorMapa("http")
                    raise ErroProvedorMapa("recusada" if status in STATUS_RECUSADA else "status")
                # Corpo de erro ilegível não é falha de formato: só a resposta 200 conta.
                ilegivel = "formato" if status == 200 else "recusada"
                if resp.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ErroProvedorMapa(ilegivel)
                bruto = bytearray()
                for parte in resp.iter_bytes():
                    bruto += parte
                    if len(bruto) > MAX_BYTES_RESPOSTA:
                        raise ErroProvedorMapa(ilegivel)
                    if time.monotonic() > limite:
                        raise ErroProvedorMapa("timeout")
        except ErroProvedorMapa:
            raise
        except httpx.TimeoutException:
            raise ErroProvedorMapa("timeout") from None
        except Exception:  # rede, TLS, protocolo: sem repassar a mensagem (pode conter a URL)
            raise ErroProvedorMapa("rede") from None
        if status == 200:
            return _ler_json(bytes(bruto))
        try:
            erro = _ler_json(bytes(bruto)).get("error")
        except ErroProvedorMapa:
            raise ErroProvedorMapa("recusada") from None
        codigo = erro.get("code") if isinstance(erro, dict) else None
        sem_rota = isinstance(codigo, int) and codigo in CODIGOS_SEM_ROTA
        raise ErroProvedorMapa("sem_rota" if sem_rota else "recusada")


def criar_provedor_mapa(nome: str, chave: str, foco: Ponto | None = None) -> ProvedorMapa:
    if nome == "openrouteservice":
        return ProvedorOpenRouteService(chave, foco)
    raise ValueError("provedor de mapa desconhecido")
