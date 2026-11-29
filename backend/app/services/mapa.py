"""Trajeto no mapa: permissão, recurso ligado, validação e apresentação.

Mensagens de erro fixas: nunca ecoam o texto digitado nem coordenadas. Nada é logado aqui.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.config import Config
from app.errors import ErroApi, RecursoDesligado, RequisicaoInvalida, SemPermissao
from app.mapa.central import (
    CASAS_ROTA,
    MOTIVOS_TEXTO_LIVRE,
    CentralMapa,
    MapaIndisponivel,
    arredondar,
)
from app.mapa.provedores import (
    MAX_ROTULO,
    Endereco,
    Ponto,
    Rota,
    criar_ponto,
    limpar_rotulo,
    tem_coordenadas,
)
from app.modelos import Perfil
from app.repositorios.base import Repositorio
from app.services.perfis import permissoes
from app.services.validacao import MAX_TRAJETO, limpar_texto

MIN_CONSULTA, MAX_CONSULTA = 3, 150
MIN_ALFANUMERICOS = 2
MAX_RESULTADOS = 5
DISTANCIA_MAX_KM = 500
PRECISAO_MAX_M = 1000  # leitura do aparelho com erro maior não vira origem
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
MSG_DESTINO = (
    f"Informe o nome do destino (até {MAX_ROTULO} caracteres), como um endereço ou local, "
    "sem coordenadas nem links."
)
MSG_TRAJETO_COORDENADAS = (
    "Descreva o trajeto com nomes de lugares ou endereços, sem coordenadas nem links."
)
MSG_ESCOLHER = "Escolha a origem e o destino do trajeto no mapa."
MSG_DESCREVER = (
    "O serviço de mapa está indisponível no momento. Descreva o trajeto no campo de texto para "
    "continuar."
)
# Origem gravada com 3 casas (~110 m): pode ser a residência. O banco recusa mais precisão (CHECK).
CASAS_ORIGEM = 3
ROTULO_SEM_ENDERECO = "Ponto escolhido no mapa"  # o provedor não conhece o endereço da origem


class TrajetoTextoNecessario(ErroApi):
    """Mapa indisponível (constatado pelo servidor) e nenhum texto enviado."""

    status, codigo = 503, "trajeto_texto_necessario"

    def __init__(self) -> None:
        super().__init__(MSG_DESCREVER, campo="trajeto")


@dataclass(frozen=True)
class LocaisTrajeto:
    """Pontos validados do corpo da criação. `origem` é o ponto EXATO: só serve ao rótulo."""

    origem: Ponto = field(repr=False)
    destino: Ponto = field(repr=False)
    destino_rotulo: str = field(repr=False)


@dataclass(frozen=True)
class TrajetoPlanejado:
    texto: str = field(repr=False)  # vai em `requisicoes.trajeto`
    colunas: dict[str, Any] = field(repr=False)  # linha de `requisicoes_trajetos`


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


def rotulo_endereco(endereco: Endereco | None) -> str | None:
    """Rua, bairro e cidade (D4); sem rua nem bairro, só a cidade; None se nada servir."""
    if endereco is None:
        return None
    partes: list[str] = []
    for parte in (endereco.rua, endereco.bairro, endereco.cidade):
        if parte and parte.casefold() not in {p.casefold() for p in partes}:
            partes.append(parte)
    for candidato in (", ".join(partes), endereco.cidade):
        rotulo = limpar_rotulo(candidato)
        if rotulo is not None and not tem_coordenadas(rotulo):
            return rotulo
    return None


def aproximar_origem(ponto: Ponto) -> Ponto:
    return arredondar(ponto, CASAS_ORIGEM)


def _conferir_extremos(origem: Ponto, destino: Ponto) -> Ponto:
    """Valida os extremos e devolve a origem APROXIMADA (a única usada na rota e na gravação)."""
    aproximada = aproximar_origem(origem)
    alvo = arredondar(destino, CASAS_ROTA)
    if alvo in (arredondar(origem, CASAS_ROTA), arredondar(aproximada, CASAS_ROTA)):
        raise RequisicaoInvalida(MSG_IGUAIS, campo="destino")
    if distancia_reta_m(aproximada, destino) > DISTANCIA_MAX_KM * 1000:
        raise RequisicaoInvalida(MSG_DISTANCIA, codigo=COD_DISTANCIA, campo="destino")
    return aproximada


def validar_trajeto_mapa(valor: Any) -> LocaisTrajeto:
    """`trajeto_mapa` da criação: só {origem, destino}; distância, duração ou rota são recusadas.
    O rótulo da origem enviado é ignorado (o servidor gera o dele)."""
    dados = _objeto(valor, {"origem", "destino"})
    origem, destino = _local(dados["origem"], "origem"), _local(dados["destino"], "destino")
    rotulo = limpar_rotulo(dados["destino"].get("rotulo"))
    if rotulo is None or tem_coordenadas(rotulo):
        raise RequisicaoInvalida(MSG_DESTINO, campo="destino")
    _conferir_extremos(origem, destino)
    return LocaisTrajeto(origem, destino, rotulo)


def conferir_trajeto_digitado(texto: str) -> str:
    """Texto da reserva (D2): a mesma recusa dos rótulos. Só se usa com o recurso ligado."""
    if tem_coordenadas(texto):
        raise RequisicaoInvalida(MSG_TRAJETO_COORDENADAS, campo="trajeto")
    return texto


def montar_texto_trajeto(origem: str, destino: str, rota: Rota) -> str:
    texto = (
        f"{origem} → {destino} "
        f"({texto_distancia(rota.distancia_m)}, ~{texto_duracao(rota.duracao_s)})"
    )
    return texto[:MAX_TRAJETO]  # rótulos de até 150: o corte é só defesa


def apresentar_trajeto(linha: dict[str, Any]) -> dict[str, Any]:
    """Resposta do detalhe: rótulos, pontos, textos prontos e geometria."""

    def local(papel: str) -> dict[str, Any]:
        return {
            "rotulo": linha[f"{papel}_rotulo"],
            "latitude": float(linha[f"{papel}_latitude"]),
            "longitude": float(linha[f"{papel}_longitude"]),
        }

    distancia, duracao = int(linha["distancia_m"]), int(linha["duracao_s"])
    return {
        "origem": local("origem"),
        "destino": local("destino"),
        "distancia_m": distancia,
        "duracao_s": duracao,
        "distancia_texto": texto_distancia(distancia),
        "duracao_texto": texto_duracao(duracao),
        "geometria": linha["geometria"],
        "provedor": linha["provedor"],
    }


def _consulta(corpo: Any) -> str:
    valor = _objeto(corpo, {"q"}, frozenset({"foco"}))["q"]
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
                "precisao_max_m": PRECISAO_MAX_M,
            },
            "texto_livre_permitido": self.texto_livre_permitido(),
        }

    def texto_livre_permitido(self) -> bool:
        """D2: só quando o próprio servidor constata o mapa indisponível."""
        return self._central.indisponivel()

    def planejar(self, perfil: Perfil, locais: LocaisTrajeto) -> TrajetoPlanejado | None:
        """Rótulo da origem, rota recalculada e texto do trajeto. None = mapa indisponível por um
        motivo de D2 (quem cria pode usar o texto); as demais falhas sobem como erro da API."""
        try:
            origem_rotulo = self._rotulo_origem(locais.origem, perfil.id) or ROTULO_SEM_ENDERECO
            origem = aproximar_origem(locais.origem)
            rota = self._calcular(origem, locais.destino, perfil.id)
            provedor = self._central.nome_provedor
        except MapaIndisponivel as e:
            if e.motivo in MOTIVOS_TEXTO_LIVRE:
                return None
            raise
        return TrajetoPlanejado(
            montar_texto_trajeto(origem_rotulo, locais.destino_rotulo, rota),
            {
                "origem_rotulo": origem_rotulo,
                "origem_latitude": origem.latitude,
                "origem_longitude": origem.longitude,
                "destino_rotulo": locais.destino_rotulo,
                "destino_latitude": locais.destino.latitude,
                "destino_longitude": locais.destino.longitude,
                "distancia_m": rota.distancia_m,
                "duracao_s": rota.duracao_s,
                "geometria": rota.geometria,
                "provedor": provedor,
            },
        )

    def _rotulo_origem(self, ponto: Ponto, usuario: str) -> str | None:
        """Sede configurada (comparada ANTES de aproximar) ou rua, bairro e cidade do reverso."""
        sede = self._config.mapa_sede()
        if sede is not None:
            ponto_sede = arredondar(Ponto(sede[1], sede[2]), CASAS_ROTA)
            rotulo = limpar_rotulo(sede[0])
            na_sede = arredondar(ponto, CASAS_ROTA) == ponto_sede
            if na_sede and rotulo is not None and not tem_coordenadas(rotulo):
                return rotulo
        return rotulo_endereco(self._central.reverter(ponto, usuario=usuario))

    def _calcular(self, origem: Ponto, destino: Ponto, usuario: str) -> Rota:
        """`origem` já aproximada."""
        rota = self._central.rota(origem, destino, usuario=usuario)
        if rota.distancia_m > DISTANCIA_MAX_KM * 1000:
            raise RequisicaoInvalida(MSG_DISTANCIA, codigo=COD_DISTANCIA, campo="destino")
        return rota

    def buscar(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        self._exigir(perfil)
        texto = _consulta(corpo)
        foco = corpo.get("foco")
        perto = None if foco is None else _ponto(_objeto(foco, {"latitude", "longitude"}), "foco")
        lugares = self._central.buscar(texto, MAX_RESULTADOS, foco=perto, usuario=perfil.id)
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
        # Mesmo rótulo gravado na criação; None: ponto sem endereço conhecido
        return {"rotulo": self._rotulo_origem(ponto, perfil.id)}

    def rota(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        self._exigir(perfil)
        dados = _objeto(corpo, {"origem", "destino"})
        origem, destino = _local(dados["origem"], "origem"), _local(dados["destino"], "destino")
        # Origem aproximada também na prévia: mesma rota (e mesmo cache) da criação.
        rota = self._calcular(_conferir_extremos(origem, destino), destino, perfil.id)
        return {
            "distancia_m": rota.distancia_m,
            "duracao_s": rota.duracao_s,
            "distancia_texto": texto_distancia(rota.distancia_m),
            "duracao_texto": texto_duracao(rota.duracao_s),
            "geometria": rota.geometria,
        }
