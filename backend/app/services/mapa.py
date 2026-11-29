"""Trajeto no mapa: permissão, recurso ligado, validação e apresentação.

Mensagens de erro fixas: nunca ecoam o texto digitado nem coordenadas. Nada é logado aqui.
"""

from __future__ import annotations

import math
from typing import Any

from app.config import Config
from app.errors import RecursoDesligado, RequisicaoInvalida, SemPermissao
from app.mapa.central import CASAS_ROTA, CentralMapa, arredondar
from app.mapa.provedores import MAX_ROTULO, Ponto, criar_ponto
from app.modelos import Perfil
from app.repositorios.base import Repositorio
from app.services.perfis import permissoes
from app.services.validacao import limpar_texto

MIN_CONSULTA, MAX_CONSULTA = 3, 150
MIN_ALFANUMERICOS = 2
MAX_RESULTADOS = 5
DISTANCIA_MAX_KM = 500
RAIO_TERRA_M = 6_371_000

MSG_DESLIGADO = "O trajeto no mapa está desligado nas Configurações."
MSG_CORPO = "Envie apenas os campos esperados, em um objeto JSON."
MSG_CONSULTA = (
    f"Digite de {MIN_CONSULTA} a {MAX_CONSULTA} caracteres para buscar, com ao menos "
    f"{MIN_ALFANUMERICOS} letras ou números."
)
MSG_COORDENADA = "Informe latitude e longitude válidas."
MSG_ROTULO = f"O rótulo do local deve ser um texto de até {MAX_ROTULO} caracteres."
MSG_IGUAIS = "A origem e o destino devem ser diferentes."
MSG_DISTANCIA = f"O trajeto passa da distância máxima de {DISTANCIA_MAX_KM} km."
COD_DISTANCIA = "distancia_maxima_excedida"


def texto_distancia(metros: int) -> str:
    if metros < 1000:
        return f"{metros} m"
    if metros < 99_950:
        return f"{metros / 1000:.1f} km".replace(".", ",")
    return f"{round(metros / 1000)} km"


def texto_duracao(segundos: int) -> str:
    minutos = max(1, round(segundos / 60))
    if minutos < 60:
        return f"{minutos} min"
    horas, resto = divmod(minutos, 60)
    return f"{horas} h {resto:02d} min" if resto else f"{horas} h"


def distancia_reta_m(a: Ponto, b: Ponto) -> float:
    """Haversine: piso da distância por via (recusa cedo, sem gastar cota do provedor)."""
    la, lb = math.radians(a.latitude), math.radians(b.latitude)
    dlat, dlon = lb - la, math.radians(b.longitude - a.longitude)
    h = math.sin(dlat / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(dlon / 2) ** 2
    return 2 * RAIO_TERRA_M * math.asin(min(1.0, math.sqrt(h)))


def _objeto(corpo: Any, obrigatorios: set[str], opcionais: frozenset[str] = frozenset()) -> Any:
    if (
        not isinstance(corpo, dict)
        or not obrigatorios <= set(corpo)
        or set(corpo) - obrigatorios - opcionais
    ):
        raise RequisicaoInvalida(MSG_CORPO)
    return corpo


def _ponto(dados: dict[str, Any], campo: str | None = None) -> Ponto:
    ponto = criar_ponto(dados["latitude"], dados["longitude"])
    if ponto is None:
        raise RequisicaoInvalida(MSG_COORDENADA, campo=campo)
    return ponto


def _local(valor: Any, campo: str) -> Ponto:
    """Extremo da rota. O rótulo é só validado: não vai ao provedor."""
    dados = _objeto(valor, {"latitude", "longitude"}, frozenset({"rotulo"}))
    rotulo = dados.get("rotulo")
    if rotulo is not None and (not isinstance(rotulo, str) or len(rotulo) > MAX_ROTULO):
        raise RequisicaoInvalida(MSG_ROTULO, campo=campo)
    return _ponto(dados, campo)


def _consulta(corpo: Any) -> str:
    valor = _objeto(corpo, {"q"})["q"]
    if isinstance(valor, str):
        texto = " ".join(limpar_texto(" ".join(valor.split())).split())
        uteis = sum(c.isalnum() for c in texto)
        if MIN_CONSULTA <= len(texto) <= MAX_CONSULTA and uteis >= MIN_ALFANUMERICOS:
            return texto
    raise RequisicaoInvalida(MSG_CONSULTA, campo="q")


class ServicoMapa:
    def __init__(self, repo: Repositorio, central: CentralMapa, config: Config) -> None:
        self._repo = repo
        self._central = central
        self._config = config

    def _exigir(self, perfil: Perfil) -> None:
        """Mesma regra de quem cria requisição; depois, o recurso ligado."""
        cfg = self._repo.ler_configuracoes()
        if "criar_requisicao" not in permissoes(perfil, cfg):
            raise SemPermissao("Você não tem permissão para esta ação.")
        if not cfg.trajeto_mapa:
            raise RecursoDesligado(MSG_DESLIGADO)

    def configuracao(self, perfil: Perfil) -> dict[str, Any]:
        self._exigir(perfil)
        sede = self._config.mapa_sede()
        return {
            "origem_padrao": (
                None
                if sede is None
                else {"rotulo": sede[0], "latitude": sede[1], "longitude": sede[2]}
            ),
            "limites": {
                "consulta_min": MIN_CONSULTA,
                "consulta_max": MAX_CONSULTA,
                "resultados_max": MAX_RESULTADOS,
                "rotulo_max": MAX_ROTULO,
                "distancia_max_km": DISTANCIA_MAX_KM,
            },
        }

    def buscar(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        self._exigir(perfil)
        lugares = self._central.buscar(_consulta(corpo), MAX_RESULTADOS, usuario=perfil.id)
        return {
            "itens": [
                {
                    "rotulo": lugar.rotulo,
                    "latitude": lugar.ponto.latitude,
                    "longitude": lugar.ponto.longitude,
                }
                for lugar in lugares
            ]
        }

    def reverter(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        self._exigir(perfil)
        ponto = _ponto(_objeto(corpo, {"latitude", "longitude"}))
        # None: ponto sem endereço conhecido
        return {"rotulo": self._central.reverter(ponto, usuario=perfil.id)}

    def rota(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        self._exigir(perfil)
        dados = _objeto(corpo, {"origem", "destino"})
        origem, destino = _local(dados["origem"], "origem"), _local(dados["destino"], "destino")
        if arredondar(origem, CASAS_ROTA) == arredondar(destino, CASAS_ROTA):
            raise RequisicaoInvalida(MSG_IGUAIS, campo="destino")
        limite_m = DISTANCIA_MAX_KM * 1000
        if distancia_reta_m(origem, destino) > limite_m:
            raise RequisicaoInvalida(MSG_DISTANCIA, codigo=COD_DISTANCIA, campo="destino")
        rota = self._central.rota(origem, destino, usuario=perfil.id)
        if rota.distancia_m > limite_m:
            raise RequisicaoInvalida(MSG_DISTANCIA, codigo=COD_DISTANCIA, campo="destino")
        return {
            "distancia_m": rota.distancia_m,
            "duracao_s": rota.duracao_s,
            "distancia_texto": texto_distancia(rota.distancia_m),
            "duracao_texto": texto_duracao(rota.duracao_s),
            "geometria": rota.geometria,
        }
