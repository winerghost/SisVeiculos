"""Regra de negócio das requisições: máquina de estados, permissões e anti-IDOR.

O banco repete estas regras (triggers) e registra a auditoria de cada transição; aqui
elas são aplicadas antes, para devolver mensagens claras e `acoes_permitidas`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.errors import (
    ChecklistObrigatorio,
    Conflito,
    KmAltoConfirmar,
    NaoEncontrado,
    RecursoDesligado,
    RequisicaoInvalida,
    SemPermissao,
    TransicaoInvalida,
    VeiculoIndisponivel,
    VeiculoOcupado,
)
from app.fuso import FUSO
from app.modelos import Configuracoes, Perfil, Requisicao
from app.notificacoes import Notificador, NotificadorNulo
from app.repositorios.auth_admin import AuthAdmin
from app.repositorios.base import Repositorio
from app.services import avaliacao as avaliacoes
from app.services import mensagens
from app.services.chegada import ESTADOS_COM_PREVISAO, chegada_prevista
from app.services.filtros_listagem import validar_filtros_listagem
from app.services.fotos_exibicao import FotosExibicao
from app.services.horario_saida import (
    horario_referencia,
    situacao_do_horario,
    validar_hora_saida_nao_passada,
)
from app.services.localizacao import validar_localizacao
from app.services.mapa import MSG_DESLIGADO as MSG_MAPA_DESLIGADO
from app.services.mapa import (
    MSG_ESCOLHER,
    LocaisTrajeto,
    ServicoMapa,
    TrajetoTextoNecessario,
    apresentar_trajeto,
    conferir_trajeto_digitado,
    validar_trajeto_mapa,
)
from app.services.validacao import (
    KM_LIMITE_CONFIRMACAO,
    _texto,
    validar_criacao,
    validar_km,
    validar_trajeto_texto,
    validar_uuid,
)

log = logging.getLogger(__name__)

STAFF = frozenset({"autorizador", "admin"})
STATUS_VALIDOS = frozenset(
    {"solicitada", "autorizada", "em_uso", "concluida", "negada", "cancelada"}
)
MSG_MOTORISTA_DESLIGADO = "O perfil Motorista está desligado nas Configurações."
MSG_MOTORISTA_INVALIDO = (
    "O motorista informado não existe, está inativo ou não tem o perfil motorista."
)
ESTADOS_ATRIBUICAO = ("autorizada", "em_uso")  # onde o motorista pode ser atribuído ou trocado
ACOES_MOTORISTA = frozenset({"registrar_saida", "registrar_chegada"})
# Vigilante: registra saída/chegada de QUALQUER requisição nestes estados (e só isso).
ESTADOS_VIGILANTE = ("autorizada", "em_uso")
# Arquivar é uma preferência PESSOAL (tabela `requisicoes_arquivadas`): só estados terminais.
ESTADOS_ARQUIVAVEIS = frozenset({"concluida", "negada", "cancelada"})
MSG_NAO_ARQUIVAVEL = (
    "Só é possível arquivar ou desarquivar uma requisição concluída, negada ou cancelada. "
    "Requisições em aberto não podem ser arquivadas."
)
LIMITE_SELETOR = 200  # motoristas ativos devolvidos para o seletor de quem autoriza
MSG_OCUPADO = (
    "Este veículo já possui uma requisição em aberto. "
    "Ele só aceita novo pedido após a conclusão, negativa ou cancelamento da anterior."
)


@dataclass(frozen=True)
class Transicao:
    origem: frozenset[str]
    destino: str
    campo_ator: str
    mensagem_estado: str


# Máquina de estados (espelha o trigger do banco).
TRANSICOES: dict[str, Transicao] = {
    "autorizar": Transicao(
        frozenset({"solicitada"}),
        "autorizada",
        "autorizado_por",
        "Só é possível autorizar uma requisição solicitada.",
    ),
    "negar": Transicao(
        frozenset({"solicitada"}),
        "negada",
        "autorizado_por",
        "Só é possível negar uma requisição solicitada.",
    ),
    "registrar_saida": Transicao(
        frozenset({"autorizada"}),
        "em_uso",
        "saida_registrada_por",
        "A saída só pode ser registrada em requisição autorizada.",
    ),
    "registrar_chegada": Transicao(
        frozenset({"em_uso"}),
        "concluida",
        "chegada_registrada_por",
        "A chegada só pode ser registrada em requisição em uso.",
    ),
    "cancelar": Transicao(
        frozenset({"solicitada", "autorizada"}),
        "cancelada",
        "cancelada_por",
        "Esta requisição não pode mais ser cancelada.",
    ),
}


# Categoria de cada ação (fonte única; o front só agrupa e ordena, nunca decide). `cancelar` é
# "decidir" para a equipe e "solicitar" para o dono sem papel de equipe (ver `_categoria`).
CATEGORIA_ACAO: dict[str, str] = {
    "avaliar_viagem": "solicitar",
    "cancelar": "decidir",
    "autorizar": "decidir",
    "negar": "decidir",
    "registrar_saida": "operar",
    "registrar_chegada": "operar",
    "atribuir_motorista": "designar",
    "ver_checklist": "consultar",
    "ver_localizacao": "consultar",
    "compartilhar_imagem": "consultar",
    "ver_trajeto_mapa": "consultar",
    "ver_mensagens": "consultar",
    "arquivar": "organizar",
    "desarquivar": "organizar",
}
ORDEM_CATEGORIAS = ("solicitar", "decidir", "operar", "designar", "consultar", "organizar")
ESTADOS_CHECKLIST = ("autorizada", "em_uso", "concluida")

EVENTO_POR_ACAO = {
    "autorizar": "requisicao.autorizada",
    "negar": "requisicao.negada",
    "registrar_saida": "requisicao.saida",
    "registrar_chegada": "requisicao.chegada",
    "cancelar": "requisicao.cancelada",
}
EVENTO_MOTORISTA_ALTERADO = "requisicao.motorista_alterado"

# Ações que exigem `motivo` (coluna `requisicoes.motivo`) -> verbo usado na mensagem de erro.
# O motivo é texto livre: nunca vai a log nem a push/notificação interna. No n8n só sai nos
# blocos `cancelamento.motivo` e `negacao.motivo` (exceção LGPD aprovada em 2026-11-27).
ACOES_COM_MOTIVO = {"negar": "negar", "cancelar": "cancelar"}
MAX_MOTIVO = 500
SEM_TETO = 2**31  # `_texto` sem limite próprio (o teto do motivo tem mensagem específica)

# Webhook n8n em saída/chegada: a linha da requisição e a do veículo vão INTEIRAS, lidas com
# select('*') por métodos próprios do repositório (`obter_requisicao_completa`,
# `obter_veiculo_completo`), então coluna nova no banco chega sem mexer em COLUNAS_REQ. Os filtros
# finos ficam no n8n (decisão do dono do projeto). Só chaves cujo NOME contenha um destes trechos
# (segredo, acesso, e-mail, CPF, telefone) ficam de fora, em qualquer nível de aninhamento. Não é
# allowlist. Telefone/celular SEGUEM na denylist: a exceção aprovada em 2026-11-15 (WhatsApp) cobre
# só `perfis.telefone`, que sai à parte em `contatos` e nas pessoas de `detalhes` (`_contato`, fora
# deste filtro). O mesmo vale para o e-mail (aprovado em 2026-11-15): só o de login (auth.users),
# montado em `_contato`; coluna `email` em requisição/veículo/localização segue barrada aqui.
# Coluna futura com telefone ou e-mail de terceiro não vaza sem revisão de LGPD.
DENYLIST_WEBHOOK_REQ = re.compile(
    r"email|e_mail|token|senha|password|secret|key|caminho|path|url|cpf|telefone|celular",
    re.IGNORECASE,
)


def filtrar_denylist_webhook(valor: Any) -> Any:
    """Remove, recursivamente em dicts e listas, as chaves que casam com a denylist."""
    if isinstance(valor, dict):
        return {
            k: filtrar_denylist_webhook(v)
            for k, v in valor.items()
            if not DENYLIST_WEBHOOK_REQ.search(str(k))
        }
    if isinstance(valor, list):
        return [filtrar_denylist_webhook(v) for v in valor]
    return valor


def _milhar(n: int) -> str:
    """Inteiro com ponto de milhar (pt-BR), sem depender do locale do servidor."""
    return f"{n:,}".replace(",", ".")


def _contato(pid: str, dados: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """{id, nome, telefone, email} de uma pessoa para o webhook n8n (nunca CPF).

    `email` é o de login (auth.users), mesclado em `dados` por `_pessoas_webhook`; exceção
    LGPD aprovada em 2026-11-15, igual ao telefone. Só vai ao payload do webhook."""
    d = dados.get(pid) or {}
    return {
        "id": pid,
        "nome": d.get("nome"),
        "telefone": d.get("telefone"),
        "email": d.get("email"),
    }


PESSOA_VAZIA: dict[str, Any] = {"id": None, "nome": None, "telefone": None, "email": None}

# Fonte do bloco `resumo` do webhook (exceção LGPD aprovada em 2026-11-15). Allowlist explícita:
# nunca `observacao` nem outra coluna.
CAMPOS_FONTE_RESUMO = ("nome_solicitante", "hora_saida", "trajeto")


def montar_resumo_webhook(req: Requisicao) -> dict[str, Any]:
    """{nome_solicitante, hora_saida (ISO UTC), hora_saida_fmt (Brasília), trajeto} para o n8n.

    Lança KeyError/ValueError se faltar campo ou a data for inválida (quem chama omite o bloco)."""
    bruto = req["hora_saida"]
    prevista = bruto if isinstance(bruto, datetime) else datetime.fromisoformat(str(bruto))
    if prevista.tzinfo is None:
        raise ValueError("hora_saida sem fuso")
    return {
        "nome_solicitante": req["nome_solicitante"],
        "hora_saida": prevista.astimezone(UTC).isoformat(),
        "hora_saida_fmt": f"{prevista.astimezone(FUSO):%d/%m/%Y %H:%M}",
        "trajeto": req["trajeto"],
    }


# Bloco `detalhes.trajeto_mapa` do webhook: (chave enviada, coluna lida). Allowlist (D12).
CAMPOS_TRAJETO_WEBHOOK = (
    ("origem", "origem_rotulo"),
    ("destino", "destino_rotulo"),
    ("distancia_m", "distancia_m"),
    ("duracao_s", "duracao_s"),
    ("provedor", "provedor"),
)

ACOES_COM_DETALHES = frozenset({"registrar_saida", "registrar_chegada"})

CAMPOS_ATORES = ("autorizado_por", "saida_registrada_por", "chegada_registrada_por")
# Quem fez cada evento do histórico (campo `por`): inclui o dono (Solicitada) e quem cancelou.
CAMPOS_AUTORES_HISTORICO = ("usuario_id", *CAMPOS_ATORES, "cancelada_por")


def montar_historico(
    req: Requisicao, nomes: dict[str, str] | None = None, *, incluir_por: bool = True
) -> list[dict[str, Any]]:
    """Linha do tempo montada no servidor; só entram os eventos que já ocorreram.

    `por` é o nome (só `perfis.nome`) de quem fez o evento; None se desconhecido. Visão do
    solicitante (`incluir_por=False`): o campo `por` não é devolvido.
    """
    nomes = nomes or {}
    eventos = [
        ("Solicitada", req.get("criado_em"), req.get("usuario_id"), None),
        (
            "Negada" if req.get("status") == "negada" else "Autorizada",
            req.get("autorizado_em"),
            req.get("autorizado_por"),
            None,
        ),
        (
            "Saída registrada",
            req.get("saida_real_em"),
            req.get("saida_registrada_por"),
            req.get("km_saida"),
        ),
        (
            "Chegada registrada",
            req.get("chegada_real_em"),
            req.get("chegada_registrada_por"),
            req.get("km_chegada"),
        ),
        ("Cancelada", req.get("cancelada_em"), req.get("cancelada_por"), None),
    ]
    # `km` (odômetro do veículo, não é dado pessoal) só aparece quando gravado.
    return [
        {
            "rotulo": r,
            "quando": q,
            **({"por": nomes.get(a or "")} if incluir_por else {}),
            **({} if km is None else {"km": km}),
        }
        for r, q, a, km in eventos
        if q
    ]


ETAPAS_FLUXO = ("solicitada", "autorizada", "em_uso", "concluida")
ROTULOS_ETAPA = {
    "solicitada": "Solicitada",
    "autorizada": "Autorizada",
    "em_uso": "Em uso",
    "concluida": "Concluída",
    "negada": "Negada",
    "cancelada": "Cancelada",
}
PAPEL_EQUIPE = "Autorizador"  # visão do solicitante: só o papel, nunca o nome da equipe
# chave da etapa -> (coluna do carimbo, coluna de quem agiu)
FONTES_ETAPA = {
    "solicitada": ("criado_em", "usuario_id"),
    "autorizada": ("autorizado_em", "autorizado_por"),
    "negada": ("autorizado_em", "autorizado_por"),
    "em_uso": ("saida_real_em", "saida_registrada_por"),
    "concluida": ("chegada_real_em", "chegada_registrada_por"),
    "cancelada": ("cancelada_em", "cancelada_por"),
}


def _instante(valor: Any) -> datetime | None:
    if not isinstance(valor, str):
        return None
    try:
        dt = datetime.fromisoformat(valor)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _segundos(inicio: datetime | None, fim: datetime | None) -> int | None:
    if inicio is None or fim is None:
        return None
    return max(0, int((fim - inicio).total_seconds()))


def montar_linha_do_tempo(
    req: Requisicao,
    nomes: dict[str, str] | None = None,
    *,
    ocultar_nomes: bool = False,
    agora: datetime | None = None,
) -> dict[str, Any]:
    """Linha do tempo por etapas, montada no servidor a partir das colunas de `requisicoes`.

    Em andamento: 4 etapas (solicitada, autorizada, em_uso, concluida); a etapa do estado atual é
    `atual`, as seguintes `pendente`. Negada e cancelada encerram a linha (sem etapas futuras).
    `ocultar_nomes` (visão do solicitante): só o nome do próprio dono; a equipe aparece como papel.
    """
    nomes = nomes or {}
    agora = agora or datetime.now(UTC)
    status = req.get("status")
    if status == "negada":
        chaves = ["solicitada", "negada"]
    elif status == "cancelada":
        chaves = ["solicitada", *(["autorizada"] if req.get("autorizado_em") else []), "cancelada"]
    else:
        chaves = list(ETAPAS_FLUXO)
    encerrada = status in {"negada", "cancelada", "concluida"}
    indice_atual = chaves.index(status) if status in chaves and not encerrada else -1

    etapas: list[dict[str, Any]] = []
    anterior: datetime | None = None
    for i, chave in enumerate(chaves):
        pendente = not encerrada and i > indice_atual
        if pendente:
            situacao = "pendente"
        elif i == indice_atual:
            situacao = "atual"
        elif chave in {"negada", "cancelada"}:
            situacao = chave
        else:
            situacao = "concluida"
        etapa: dict[str, Any] = {
            "chave": chave,
            "rotulo": ROTULOS_ETAPA[chave],
            "situacao": situacao,
            "em": None,
            "por": None,
            "duracao_desde_anterior_s": None,
            "decorrido_s": None,
        }
        if not pendente:
            col_em, col_por = FONTES_ETAPA[chave]
            etapa["em"] = req.get(col_em)
            etapa["por"] = _autor(req.get(col_por), req, nomes, ocultar_nomes)
            em = _instante(req.get(col_em))
            etapa["duracao_desde_anterior_s"] = _segundos(anterior, em)
            if situacao == "atual":
                etapa["decorrido_s"] = _segundos(em, agora)
            anterior = em or anterior
        etapas.append(etapa)

    etapa_atual = len(etapas) if encerrada else indice_atual + 1
    rotulo = ROTULOS_ETAPA.get(str(status), str(status)).lower()
    return {
        "desfecho": status if encerrada else "em_andamento",
        "etapa_atual": etapa_atual,
        "total_etapas": len(etapas),
        "texto_equivalente": f"Etapa {etapa_atual} de {len(etapas)}: {rotulo}",
        "gerado_em": agora.isoformat(),
        "etapas": etapas,
    }


def _autor(
    ator: Any, req: Requisicao, nomes: dict[str, str], ocultar_nomes: bool
) -> dict[str, str] | None:
    if not ator:
        return None
    if ocultar_nomes and ator != req.get("usuario_id"):
        # Sem nome da equipe; o motorista designado aparece como tal (id já conhecido da viagem).
        return {"papel": "Motorista" if ator == req.get("motorista_id") else PAPEL_EQUIPE}
    nome = nomes.get(ator)
    return {"nome": nome} if nome else None


class ServicoRequisicoes:
    def __init__(
        self,
        repo: Repositorio,
        *,
        notificador: Notificador | None = None,
        fotos: FotosExibicao | None = None,
        relogio: Callable[[], datetime] | None = None,
        auth: AuthAdmin | None = None,
        mapa: ServicoMapa | None = None,
    ) -> None:
        self._repo = repo
        self._mapa = mapa  # trajeto no mapa; None = provedor não configurado
        self._auth = auth  # só para o e-mail de login no webhook n8n (best-effort)
        self._relogio: Callable[[], datetime] = relogio or (lambda: datetime.now(UTC))
        self._fotos = fotos
        self._notificador: Notificador = notificador or NotificadorNulo()

    # -- permissões -----------------------------------------------------------------
    def _pode(self, acao: str, perfil: Perfil, req: Requisicao, config: Configuracoes) -> bool:
        t = TRANSICOES[acao]
        if req["status"] not in t.origem:
            return False
        if perfil.role == "vigilante":
            # Registra saída/chegada de qualquer autorizada/em_uso; nunca autoriza, nega
            # nem cancela (a origem do estado já foi checada acima).
            return acao in ACOES_MOTORISTA
        if perfil.role == "motorista":
            # Só registra saída/chegada das PRÓPRIAS viagens e só com o recurso ligado.
            return (
                acao in ACOES_MOTORISTA
                and config.motorista
                and config.motorista_registra
                and req.get("motorista_id") == perfil.id
            )
        if acao == "cancelar":
            if perfil.role in STAFF:
                return True
            # Solicitante: só a própria e só enquanto solicitada.
            return req["usuario_id"] == perfil.id and req["status"] == "solicitada"
        if perfil.role not in STAFF:
            return False
        if acao in {"autorizar", "negar"} and req["usuario_id"] == perfil.id:
            return config.autorizador_decide_propria  # flag das Configurações (padrão: desligada)
        return True

    def acoes_permitidas(
        self,
        perfil: Perfil,
        req: Requisicao,
        config: Configuracoes | None = None,
        arquivadas: set[str] | None = None,
        *,
        tem_trajeto: bool = False,
        pode_avaliar: bool = False,
        detalhe: bool = False,
    ) -> list[str]:
        """Ações da requisição para este usuário. `arquivadas`: ids que ele já arquivou (lote);
        None consulta o banco só para o caso necessário. `tem_trajeto`: recurso do mapa ligado e
        trajeto gravado (só o detalhe informa; nunca nas listas). `pode_avaliar`: idem, para a
        avaliação da viagem. `detalhe`: libera as ações que só existem no detalhe."""
        config = config or self._repo.ler_configuracoes()
        acoes = [a for a in TRANSICOES if self._pode(a, perfil, req, config)]
        if self._pode_atribuir(perfil, req, config):
            acoes.append("atribuir_motorista")
        if self._pode_ver_checklist(perfil, req, config):
            acoes.append("ver_checklist")
        if perfil.role == "admin" and req.get("saida_real_em"):
            acoes.append("ver_localizacao")  # só o admin lê as coordenadas (LGPD)
        if config.compartilhar_imagem:
            # Quem chegou aqui já pode ver a requisição (filtro de dono/papel em `obter`/`listar`);
            # a imagem é gerada no aparelho só com o que a API já devolveu a este usuário.
            acoes.append("compartilhar_imagem")
        if tem_trajeto:
            acoes.append("ver_trajeto_mapa")
        com_mensagens = detalhe and config.comunicacao_requisicao
        if com_mensagens and mensagens.pode_participar(perfil, req, config):
            acoes.append("ver_mensagens")
        if pode_avaliar:
            acoes.append("avaliar_viagem")
        if self._pode_arquivar(perfil, req, config):
            if arquivadas is None:
                arquivadas = self._repo.ids_arquivados(perfil.id, {req["id"]})
            acoes.append("desarquivar" if req["id"] in arquivadas else "arquivar")
        return acoes

    @staticmethod
    def _pode_ver_checklist(perfil: Perfil, req: Requisicao, config: Configuracoes) -> bool:
        if not config.checklist or req["status"] not in ESTADOS_CHECKLIST:
            return False
        if perfil.role in STAFF:
            return True
        return perfil.role == "motorista" and req.get("motorista_id") == perfil.id

    @staticmethod
    def _pode_arquivar(perfil: Perfil, req: Requisicao, config: Configuracoes) -> bool:
        """Concluída/negada/cancelada, nunca aberta. Solicitante: a própria; equipe: qualquer;
        motorista: só as atribuídas a ele, com o recurso ligado; vigilante: as próprias e as
        concluídas em que ele registrou a saída ou a chegada."""
        if req["status"] not in ESTADOS_ARQUIVAVEIS:
            return False
        if perfil.role == "vigilante":
            return perfil.id in (
                req["usuario_id"],
                req.get("saida_registrada_por"),
                req.get("chegada_registrada_por"),
            )
        if perfil.role in STAFF:
            return True
        if perfil.role == "solicitante":
            return req["usuario_id"] == perfil.id
        if perfil.role == "motorista":
            return config.motorista and req.get("motorista_id") == perfil.id
        return False

    @staticmethod
    def _categoria(acao: str, perfil: Perfil) -> str:
        if acao == "cancelar" and perfil.role not in STAFF:
            return "solicitar"
        return CATEGORIA_ACAO[acao]

    def grupos_acao(self, perfil: Perfil, acoes: list[str]) -> dict[str, list[str]]:
        """Ações agrupadas por categoria, na ordem de exibição; só categorias não vazias."""
        por_categoria: dict[str, list[str]] = {}
        for a in acoes:
            por_categoria.setdefault(self._categoria(a, perfil), []).append(a)
        return {c: por_categoria[c] for c in ORDEM_CATEGORIAS if c in por_categoria}

    @staticmethod
    def _pode_atribuir(perfil: Perfil, req: Requisicao, config: Configuracoes) -> bool:
        return config.motorista and perfil.role in STAFF and req["status"] in ESTADOS_ATRIBUICAO

    def campos_acao(
        self,
        perfil: Perfil,
        req: Requisicao,
        config: Configuracoes,
        checklists: dict[str, set[str]] | None = None,
        seletor: dict[str, Any] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Campos extras que o front deve pedir em cada ação permitida (decididos aqui).

        `checklist_pendente`: momento cujo checklist ainda precisa ser registrado antes da ação
        (só com o recurso ligado). Na chegada só se exige o checklist de chegada.
        `seletor` (motoristas ativos e o padrão) acompanha `autorizar` com o recurso ligado.
        """
        saida: dict[str, dict[str, Any]] = {}
        if config.motorista and self._pode("autorizar", perfil, req, config):
            saida["autorizar"] = {
                "campos_obrigatorios": [],
                "campos_opcionais": ["motorista_id"],
                **({} if seletor is None else seletor),
            }
        # Localização: só o motorista a informa (autorizador/admin registrando não coleta).
        coleta = perfil.role == "motorista" and config.motorista_localizacao
        pede_km = self._pede_km(perfil, config)
        if not pede_km and not config.checklist and not coleta:
            return saida
        feitos = (checklists or {}).get(req["id"], set())
        for acao, momento in (("registrar_saida", "saida"), ("registrar_chegada", "chegada")):
            if not self._pode(acao, perfil, req, config):
                continue
            campos: list[str] = []
            if pede_km:
                if acao == "registrar_saida":
                    campos = ["km_saida"]
                else:
                    campos = (
                        ["km_chegada"]
                        if req.get("km_saida") is not None
                        else [
                            "km_saida",
                            "km_chegada",
                        ]
                    )
            entrada: dict[str, Any] = {"campos_obrigatorios": campos}
            if coleta:
                entrada["campos_obrigatorios"] = [*campos, "latitude", "longitude"]
                entrada["campos_opcionais"] = ["precisao_m"]
            if config.checklist and momento not in feitos:
                entrada["checklist_pendente"] = momento
            saida[acao] = entrada
        return saida

    @staticmethod
    def _pede_km(perfil: Perfil, config: Configuracoes) -> bool:
        """Km por perfil, sempre com a Quilometragem ligada: vigilante com `vigilante_km`;
        autorizador/admin com `autorizador_km`; motorista com `motorista_km` (que o banco só
        aceita com `motorista_registra` ligado); solicitante nunca lança km."""
        if not config.quilometragem:
            return False
        if perfil.role == "vigilante":
            return config.vigilante_km
        if perfil.role in STAFF:
            return config.autorizador_km
        if perfil.role == "motorista":
            return config.motorista_km
        return False

    def apresentar(self, perfil: Perfil, req: Requisicao) -> dict[str, Any]:
        return self.apresentar_lote(perfil, [req], detalhe=True)[0]

    def apresentar_lote(
        self, perfil: Perfil, reqs: list[Requisicao], *, detalhe: bool = False
    ) -> list[dict[str, Any]]:
        """Acrescenta ações, histórico, nomes (só `perfis.nome`) e descrição do veículo.
        `detalhe`: uma requisição só (inclui a ação do mapa, fora das listas)."""
        staff = perfil.role in STAFF
        # Solicitante: só o próprio dono (e ele mesmo como ator) é consultado; nomes, fotos e ids
        # da equipe nem são buscados (minimização).
        ids_perfis = {
            r[c]
            for r in reqs
            for c in CAMPOS_AUTORES_HISTORICO
            if r.get(c) and (staff or r[c] == r.get("usuario_id"))
        }
        ids_veiculos = {r["veiculo_id"] for r in reqs if r.get("veiculo_id")}
        ids_motoristas = {r["motorista_id"] for r in reqs if r.get("motorista_id")}
        nomes = self._repo.nomes_perfis(ids_perfis)
        nomes_motoristas = self._repo.nomes_perfis(ids_motoristas) if ids_motoristas else {}
        veiculos = self._repo.descricoes_veiculos(ids_veiculos)
        # Fotos só de quem aparece nestas requisições (já filtradas por dono/role); inativo e
        # falha do Storage resultam em null, nunca em erro.
        fotos = self._fotos.urls(ids_perfis) if self._fotos is not None else {}
        config = self._repo.ler_configuracoes()
        agora = self._relogio()
        checklists = (
            self._repo.momentos_checklist({r["id"] for r in reqs}) if config.checklist else {}
        )
        arquivadas = self._arquivadas_do_usuario(perfil, reqs, config)
        seletor = self._seletor_para_autorizar(perfil, reqs, config)
        duracoes = self._duracoes_previstas(reqs, config)
        # Só no detalhe (como o mapa): as listas não consultam nem oferecem a avaliação.
        da_avaliacao = self._avaliacao(perfil, reqs[0], config, agora) if detalhe else {}
        return [
            {
                **self._sem_equipe(r, staff, perfil),
                # Sempre presentes (null se nunca gravados): desligar o recurso não esconde
                # o que já foi gravado. `km_percorrido` é calculado só no banco (trigger).
                "km_saida": r.get("km_saida"),
                "km_chegada": r.get("km_chegada"),
                "km_percorrido": r.get("km_percorrido"),
                **self._acoes(
                    perfil,
                    r,
                    config,
                    arquivadas,
                    tem_trajeto=detalhe and config.trajeto_mapa and self._tem_trajeto(r["id"]),
                    pode_avaliar=da_avaliacao.get("pode", False),
                    detalhe=detalhe,
                ),
                # Sempre presentes; só o detalhe preenche, para quem pode ver ou avaliar.
                "avaliacao": da_avaliacao.get("avaliacao"),
                "avaliacao_ate": da_avaliacao.get("ate"),
                # Preferência pessoal de quem consulta (false para quem não pode arquivar).
                "arquivada": r["id"] in arquivadas,
                # no_prazo | proximo (<= 10 min) | atrasado; null fora de solicitada/autorizada.
                "situacao_horario": situacao_do_horario(r["status"], r.get("hora_saida"), agora),
                # Chegada ao destino, só em autorizada/em_uso e com trajeto no mapa; senão null.
                "chegada_prevista_em": chegada_prevista(
                    r.get("hora_saida"), r.get("saida_real_em"), duracoes.get(r["id"])
                ),
                # Só id e nome (nunca e-mail nem unidade); null enquanto não atribuído.
                "motorista": self._motorista(r, nomes_motoristas),
                "campos_acao": self.campos_acao(perfil, r, config, checklists, seletor),
                "historico": montar_historico(r, nomes, incluir_por=staff),
                "linha_do_tempo": montar_linha_do_tempo(
                    r, nomes, ocultar_nomes=not staff, agora=agora
                ),
                "veiculo_descricao": veiculos.get(r.get("veiculo_id") or ""),
                # Só a equipe e o próprio dono veem a foto do solicitante (minimização, LGPD).
                "solicitante_foto_url": (
                    fotos.get(r.get("usuario_id") or "")
                    if staff or r.get("usuario_id") == perfil.id
                    else None
                ),
                **self._autores(r, staff, nomes, fotos),
            }
            for r in reqs
        ]

    def _acoes(
        self,
        perfil: Perfil,
        r: Requisicao,
        config: Configuracoes,
        arquivadas: set[str],
        *,
        tem_trajeto: bool,
        pode_avaliar: bool,
        detalhe: bool,
    ) -> dict[str, Any]:
        acoes = self.acoes_permitidas(
            perfil,
            r,
            config,
            arquivadas,
            tem_trajeto=tem_trajeto,
            pode_avaliar=pode_avaliar,
            detalhe=detalhe,
        )
        return {"acoes_permitidas": acoes, "grupos_acao": self.grupos_acao(perfil, acoes)}

    def _arquivadas_do_usuario(
        self, perfil: Perfil, reqs: list[Requisicao], config: Configuracoes
    ) -> set[str]:
        """Ids do lote que o próprio usuário arquivou (uma consulta; só para quem pode arquivar)."""
        candidatos = {r["id"] for r in reqs if self._pode_arquivar(perfil, r, config)}
        return self._repo.ids_arquivados(perfil.id, candidatos) if candidatos else set()

    def _seletor_para_autorizar(
        self, perfil: Perfil, reqs: list[Requisicao], config: Configuracoes
    ) -> dict[str, Any] | None:
        """Motoristas ativos (id e nome) e o padrão, se alguma requisição puder ser autorizada."""
        if not config.motorista or not any(
            self._pode("autorizar", perfil, r, config) for r in reqs
        ):
            return None
        itens, padrao = self.seletor_motoristas()
        return {"motoristas": itens, "motorista_padrao": padrao}

    def seletor_motoristas(self) -> tuple[list[dict[str, Any]], str | None]:
        """Motoristas ATIVOS (só `id` e `nome`) e o id do único ativo (None se houver 0 ou 2+)."""
        perfis = self._repo.listar_perfis(
            role="motorista", ativo=True, limite=LIMITE_SELETOR, offset=0
        )
        itens = [{"id": p["id"], "nome": p["nome"]} for p in perfis]
        return itens, (str(perfis[0]["id"]) if len(perfis) == 1 else None)

    @staticmethod
    def _motorista(r: Requisicao, nomes: dict[str, str]) -> dict[str, Any] | None:
        mid = r.get("motorista_id")
        return {"id": mid, "nome": nomes.get(mid)} if mid else None

    @staticmethod
    def _sem_equipe(r: Requisicao, staff: bool, perfil: Perfil | None = None) -> Requisicao:
        """Visão do solicitante: ids de quem agiu só permanecem se for o próprio dono.

        Vigilante vendo requisição alheia: observação e motivo (texto livre) não são devolvidos.
        """
        if staff:
            return r
        visivel = {
            k: v
            for k, v in r.items()
            if k not in CAMPOS_ATORES + ("cancelada_por", "motorista_alterado_por")
            or v == r.get("usuario_id")
        }
        if perfil is not None and perfil.role == "vigilante" and r.get("usuario_id") != perfil.id:
            visivel.pop("observacao", None)
            visivel.pop("motivo", None)
        return visivel

    @staticmethod
    def _autores(
        r: Requisicao, staff: bool, nomes: dict[str, str], fotos: dict[str, str | None]
    ) -> dict[str, Any]:
        """Nome e foto de quem autorizou/registrou. Solicitante: só se o autor é ele mesmo."""
        saida: dict[str, Any] = {}
        for campo in CAMPOS_ATORES:
            ator = r.get(campo) or ""
            if staff or (ator and ator == r.get("usuario_id")):
                saida[f"{campo}_nome"] = nomes.get(ator)
                saida[f"{campo}_foto_url"] = fotos.get(ator)
        return saida

    # -- leitura (anti-IDOR) --------------------------------------------------------
    # -- avaliação da viagem -----------------------------------------------------------
    def _avaliacao(
        self, perfil: Perfil, req: Requisicao, config: Configuracoes, agora: datetime
    ) -> dict[str, Any]:
        """{avaliacao, pode, ate} do detalhe; vazio com o recurso desligado, antes da conclusão,
        para quem não pode ver ou se a leitura falhar (o detalhe não depende dela)."""
        fim = avaliacoes.prazo_final(req)
        if not config.avaliacao_viagem or fim is None or not avaliacoes.pode_ver(perfil, req):
            return {}
        try:
            feita = self._repo.obter_avaliacao(req["id"])
        except Exception as exc:  # noqa: BLE001 - só o tipo vai ao log
            log.warning("avaliacao_viagem: consulta indisponivel (%s)", type(exc).__name__)
            return {}
        if feita is not None:
            return {"avaliacao": feita}
        if req["usuario_id"] != perfil.id or agora > fim:
            return {}
        return {"pode": True, "ate": fim.astimezone(UTC).isoformat()}

    def avaliar(self, perfil: Perfil, requisicao_id: str, corpo: Any) -> dict[str, Any]:
        config = self._repo.ler_configuracoes()
        if not config.avaliacao_viagem:
            raise RecursoDesligado(avaliacoes.MSG_DESLIGADA)
        req = self.obter(perfil, requisicao_id)  # alheia: 404
        if req["usuario_id"] != perfil.id:
            raise SemPermissao(avaliacoes.MSG_SO_DONO)
        fim = avaliacoes.prazo_final(req)
        if fim is None:
            raise TransicaoInvalida(avaliacoes.MSG_NAO_CONCLUIDA)
        if self._relogio() > fim:
            raise Conflito(avaliacoes.MSG_PRAZO, "avaliacao_prazo_encerrado")
        nota, comentario = avaliacoes.validar_corpo(corpo)
        self._repo.avaliar_viagem(req["id"], perfil.id, nota, comentario)
        return self.apresentar(perfil, req)

    def obter(self, perfil: Perfil, requisicao_id: str) -> Requisicao:
        req = self._repo.obter_requisicao(validar_uuid(requisicao_id))
        if perfil.role == "motorista":
            # Motorista: só as viagens atribuídas a ele, com o recurso ligado.
            self.exigir_motorista_ligado()
            if req is None or req.get("motorista_id") != perfil.id:
                raise NaoEncontrado("Viagem não encontrada.")
            return req
        if perfil.role == "vigilante" and req is not None:
            if req["status"] in ESTADOS_VIGILANTE:
                return req  # vê para registrar saída/chegada (só autorizada/em_uso)
            if req["status"] == "concluida" and perfil.id in (
                req.get("saida_registrada_por"),
                req.get("chegada_registrada_por"),
            ):
                return req  # a viagem que ele mesmo registrou (para arquivar/consultar)
        # 404 (e não 403) para não revelar a existência de requisição alheia.
        if req is None or (perfil.role not in STAFF and req["usuario_id"] != perfil.id):
            raise NaoEncontrado("Requisição não encontrada.")
        return req

    def exigir_motorista_ligado(self) -> None:
        if not self._repo.ler_configuracoes().motorista:
            raise RecursoDesligado(MSG_MOTORISTA_DESLIGADO)

    def listar(
        self,
        perfil: Perfil,
        *,
        status: str | None,
        limite: int,
        offset: int,
        arquivadas: bool | None = False,
        args: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """`arquivadas`: False (padrão) oculta as que o usuário arquivou, True mostra só elas,
        None mostra todas. O arquivamento é pessoal e o `total` segue o mesmo filtro.
        `args`: query string com os filtros opcionais (q, ordenar, veiculo_id, unidade),
        validados aqui por allowlist; só restringem o que o usuário já enxerga."""
        if status is not None and status not in STATUS_VALIDOS:
            raise RequisicaoInvalida("Status inválido.")
        filtros = validar_filtros_listagem(args or {})
        limite = max(1, min(limite, 100))
        offset = max(0, offset)
        dono: str | None = None if perfil.role in STAFF else perfil.id
        motorista: str | None = None
        ou_status = ESTADOS_VIGILANTE if perfil.role == "vigilante" else None
        if perfil.role == "motorista":
            # O motorista nunca é dono: enxerga só as viagens atribuídas (filtro na consulta).
            self.exigir_motorista_ligado()
            dono, motorista = None, perfil.id
        # Vigilante: soma as concluídas que ele registrou (a arquivada é preferência pessoal).
        ou_registrada_por = perfil.id if perfil.role == "vigilante" else None
        filtro_arquivo: dict[str, Any] = {"arquivador_id": perfil.id, "arquivadas": arquivadas}
        itens = self._repo.listar_requisicoes(
            usuario_id=dono,
            status=status,
            limite=limite,
            offset=offset,
            motorista_id=motorista,
            ou_status=ou_status,
            ou_registrada_por=ou_registrada_por,
            ordem=filtros.ordem,
            **filtro_arquivo,
            **filtros.para_repo(),
        )
        total = self._repo.contar_requisicoes(
            usuario_id=dono,
            status=status,
            motorista_id=motorista,
            ou_status=ou_status,
            ou_registrada_por=ou_registrada_por,
            **filtro_arquivo,
            **filtros.para_repo(),
        )
        return {"itens": self.apresentar_lote(perfil, itens), "total": total}

    # -- arquivamento pessoal -------------------------------------------------------
    def arquivar(self, perfil: Perfil, requisicao_id: str) -> dict[str, Any]:
        return self._alterar_arquivamento(perfil, requisicao_id, arquivar=True)

    def desarquivar(self, perfil: Perfil, requisicao_id: str) -> dict[str, Any]:
        return self._alterar_arquivamento(perfil, requisicao_id, arquivar=False)

    def _alterar_arquivamento(
        self, perfil: Perfil, requisicao_id: str, *, arquivar: bool
    ) -> dict[str, Any]:
        """Anti-IDOR primeiro (`obter`: 404 para o que o usuário não enxerga); idempotente.
        Só mexe em `requisicoes_arquivadas` do PRÓPRIO usuário do JWT."""
        req = self.obter(perfil, requisicao_id)
        config = self._repo.ler_configuracoes()
        if req["status"] not in ESTADOS_ARQUIVAVEIS:
            raise TransicaoInvalida(MSG_NAO_ARQUIVAVEL)
        if not self._pode_arquivar(perfil, req, config):
            raise SemPermissao("Você não tem permissão para esta ação.")
        if arquivar:
            self._repo.arquivar_requisicao(perfil.id, req["id"])
        else:
            self._repo.desarquivar_requisicao(perfil.id, req["id"])
        return self.apresentar(perfil, req)

    # -- motorista ------------------------------------------------------------------
    def validar_motorista(self, valor: Any) -> str:
        """Id de um motorista ATIVO com role motorista (lido de `perfis`, nunca do cliente)."""
        mid = validar_uuid(valor, "motorista_id")
        alvo = self._repo.obter_perfil(mid)
        if alvo is None or not alvo.ativo or alvo.role != "motorista":
            raise RequisicaoInvalida(MSG_MOTORISTA_INVALIDO, "motorista_invalido")
        return mid

    def atribuir_motorista(self, perfil: Perfil, requisicao_id: str, corpo: Any) -> dict[str, Any]:
        """Atribui, troca (ou remove, com null) o motorista de requisição autorizada/em uso.

        Após o commit notifica o n8n (`requisicao.motorista_alterado`); sem mudança, nada."""
        if perfil.role not in STAFF:
            raise SemPermissao("Você não tem permissão para esta ação.")
        config = self._repo.ler_configuracoes()
        if not config.motorista:
            raise RecursoDesligado(MSG_MOTORISTA_DESLIGADO)
        req = self.obter(perfil, requisicao_id)
        if not isinstance(corpo, dict) or set(corpo) != {"motorista_id"}:
            raise RequisicaoInvalida("Envie um objeto JSON apenas com 'motorista_id'.")
        if req["status"] not in ESTADOS_ATRIBUICAO:
            raise TransicaoInvalida(
                "O motorista só pode ser atribuído a uma requisição autorizada ou em uso."
            )
        bruto = corpo["motorista_id"]
        alvo = None if bruto is None else self.validar_motorista(bruto)
        if alvo == req.get("motorista_id"):
            return self.apresentar(perfil, req)  # sem mudança: nada a gravar (o banco recusaria)
        # O ator (autorizador/admin do JWT) viaja no mesmo UPDATE: exigência do trigger do banco.
        atualizada = self._repo.atribuir_motorista(
            req["id"],
            alvo,
            list(ESTADOS_ATRIBUICAO),
            ator_id=perfil.id,
            anterior=req.get("motorista_id"),  # outro mudou no meio do caminho: None -> 409
        )
        if atualizada is None:
            raise TransicaoInvalida("A requisição foi alterada por outra pessoa. Atualize a tela.")
        self._notificar_motorista_alterado(req.get("motorista_id"), atualizada, config)
        return self.apresentar(perfil, atualizada)

    def horario_referencia(self) -> dict[str, Any]:
        """Agora do servidor (Brasília) e sugestão arredondada para o seletor de hora de saída."""
        return horario_referencia(self._relogio())

    # -- escrita --------------------------------------------------------------------
    def criar(self, perfil: Perfil, corpo: Any) -> dict[str, Any]:
        if perfil.role == "motorista":
            raise SemPermissao("Você não tem permissão para esta ação.")
        # Desligado: `trajeto_mapa` é ignorado e o texto é obrigatório. Ligado: ver abaixo.
        mapa_ligado = self._repo.ler_configuracoes().trajeto_mapa
        dados = validar_criacao(corpo, com_trajeto=not mapa_ligado)
        locais: LocaisTrajeto | None = None
        if mapa_ligado:
            if corpo.get("trajeto_mapa") is not None:
                locais = validar_trajeto_mapa(corpo["trajeto_mapa"])
            elif self._mapa is None or self._mapa.texto_livre_permitido():
                dados["trajeto"] = self._trajeto_descrito(corpo)  # D2: mapa fora do ar agora
            else:
                raise RequisicaoInvalida(
                    MSG_ESCOLHER, "trajeto_mapa_obrigatorio", campo="trajeto_mapa"
                )
        validar_hora_saida_nao_passada(dados["hora_saida"], self._relogio())  # antes do banco
        veiculo = self._repo.obter_veiculo(dados["veiculo_id"])
        if veiculo is None or not veiculo.get("ativo", True):
            raise VeiculoIndisponivel("Veículo inexistente ou inativo.")
        # Checagem amigável; quem decide de fato é o índice único parcial do banco.
        if self._repo.veiculo_ocupado(dados["veiculo_id"]):
            raise VeiculoOcupado(MSG_OCUPADO)
        dados["usuario_id"] = perfil.id  # sempre do JWT, nunca do body
        criada = self._inserir(perfil, corpo, dados, locais)
        # Só após o banco confirmar. n8n desligado: nada é montado (nem Admin API).
        if self._notificador.ativo:
            self._entregar(
                "requisicao.criada",
                criada,
                contatos=self._contatos_webhook(criada, "requisicao.criada"),
                resumo=self._resumo_webhook(criada, "requisicao.criada"),
            )
        return self.apresentar(perfil, criada)

    def _inserir(
        self, perfil: Perfil, corpo: Any, dados: dict[str, Any], locais: LocaisTrajeto | None
    ) -> Requisicao:
        """Com pontos do mapa, o provedor só é chamado aqui (depois de toda a validação) e a
        requisição nasce com o trajeto na mesma transação. Mapa indisponível (D2): vale o texto
        do cliente, sem mapa."""
        if locais is not None:
            planejado = None if self._mapa is None else self._mapa.planejar(perfil, locais)
            if planejado is not None:
                return self._repo.criar_requisicao_com_trajeto(
                    {**dados, "trajeto": planejado.texto}, planejado.colunas
                )
            dados = {**dados, "trajeto": self._trajeto_descrito(corpo)}
        return self._repo.inserir_requisicao(dados)

    @staticmethod
    def _trajeto_descrito(corpo: dict[str, Any]) -> str:
        texto = validar_trajeto_texto(corpo, obrigatorio=False)
        if texto is None:
            raise TrajetoTextoNecessario()
        return conferir_trajeto_digitado(texto)

    # -- trajeto no mapa ------------------------------------------------------------
    def trajeto_mapa(self, perfil: Perfil, requisicao_id: str) -> dict[str, Any]:
        """Mapa do detalhe: quem pode ver a requisição (anti-IDOR em `obter`) pode vê-lo."""
        req = self.obter(perfil, requisicao_id)
        if not self._repo.ler_configuracoes().trajeto_mapa:
            raise RecursoDesligado(MSG_MAPA_DESLIGADO)
        linha = self._repo.obter_trajeto(req["id"])
        if linha is None:
            raise NaoEncontrado("Esta requisição não tem trajeto no mapa.")
        return apresentar_trajeto(linha)

    def _tem_trajeto(self, requisicao_id: str) -> bool:
        """Best-effort: falhou a leitura, a ação não aparece e a resposta segue (o banco pode já
        ter gravado a criação ou a transição). Log: só o tipo da exceção."""
        try:
            return self._repo.resumo_trajeto(requisicao_id) is not None
        except Exception as exc:  # noqa: BLE001 - nunca quebra a resposta
            log.warning("trajeto_mapa: consulta indisponivel (%s)", type(exc).__name__)
            return False

    def _duracoes_previstas(self, reqs: list[Requisicao], config: Configuracoes) -> dict[str, int]:
        """Uma consulta para o lote. Best-effort: falhou, as previsões ficam null."""
        if not (config.chegada_prevista and config.trajeto_mapa):
            return {}
        ids = {r["id"] for r in reqs if r["status"] in ESTADOS_COM_PREVISAO}
        if not ids:
            return {}
        try:
            return self._repo.duracoes_trajetos(ids)
        except Exception as exc:  # noqa: BLE001 - nunca quebra a resposta
            log.warning("chegada_prevista: consulta indisponivel (%s)", type(exc).__name__)
            return {}

    def _trajeto_webhook(self, requisicao_id: str, evento: str) -> dict[str, Any] | None:
        """Bloco `trajeto_mapa` de saída/chegada por allowlist (exceção aprovada em 2026-11-29):
        nunca coordenadas nem geometria. Best-effort: falhou, o bloco é omitido."""
        try:
            t = self._repo.resumo_trajeto(requisicao_id)
            return None if t is None else {c: t[fonte] for c, fonte in CAMPOS_TRAJETO_WEBHOOK}
        except Exception as exc:  # noqa: BLE001 - nunca quebra a ação
            log.warning("n8n: trajeto indisponivel evento=%s (%s)", evento, type(exc).__name__)
            return None

    def executar(
        self, acao: str, perfil: Perfil, requisicao_id: str, corpo: Any = None
    ) -> dict[str, Any]:
        t = TRANSICOES[acao]
        req = self.obter(perfil, requisicao_id)  # anti-IDOR antes de qualquer outra coisa
        if req["status"] not in t.origem:
            raise TransicaoInvalida(t.mensagem_estado)
        config = self._repo.ler_configuracoes()
        if not self._pode(acao, perfil, req, config):
            raise SemPermissao(self._mensagem_negada(acao, perfil, req))
        # Motivo só após anti-IDOR, estado e permissão: 404/409/403 vêm antes do 400.
        motivo = self._motivo(acao, corpo)
        self._exigir_checklist(acao, req)
        if perfil.role == "motorista":
            return self._executar_motorista(acao, perfil, req, corpo, config)
        campos = {
            "status": t.destino,
            t.campo_ator: perfil.id,
            # Negar/cancelar: o motivo vai no MESMO update da transição (nunca em log).
            **({} if motivo is None else {"motivo": motivo}),
            **self._km(acao, req, corpo, perfil),
            # Autorizador/admin NÃO coleta localização: latitude/longitude do corpo são ignoradas.
            **self._motorista_na_autorizacao(acao, perfil, corpo, config),
        }
        atualizada = self._repo.transicionar(req["id"], req["status"], campos)
        if atualizada is None:  # outra requisição mudou o estado no meio do caminho
            raise TransicaoInvalida("A requisição foi alterada por outra pessoa. Atualize a tela.")
        blocos = self._blocos_webhook(acao, perfil, req, atualizada)
        self._notificar_acao(acao, atualizada, config, blocos)  # após o commit
        return self.apresentar(perfil, atualizada)

    @staticmethod
    def _blocos_webhook(
        acao: str, perfil: Perfil, req: Requisicao, atualizada: Requisicao
    ) -> dict[str, dict[str, Any]] | None:
        """Blocos por evento do n8n (a allowlist final é `BLOCOS_POR_EVENTO`).

        Cancelar: quem originou (equipe x o próprio dono), o estado anterior e o motivo; negar:
        o motivo. O motivo sai da linha JÁ GRAVADA (`atualizada`), não do corpo; ausente, null
        (exceção LGPD aprovada em 2026-11-27). Demais ações: sem bloco."""
        motivo = atualizada.get("motivo")
        if acao == "cancelar":
            origem = "solicitante" if perfil.id == req["usuario_id"] else "equipe"
            return {
                "cancelamento": {
                    "origem": origem,
                    "status_anterior": req["status"],
                    "motivo": motivo,
                }
            }
        if acao == "negar":
            return {"negacao": {"motivo": motivo}}
        return None

    def _notificar_acao(
        self,
        acao: str,
        atualizada: Requisicao,
        config: Configuracoes,
        blocos: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Notifica o n8n; saída e chegada levam `detalhes` (aprovação LGPD), best-effort.

        Reaproveita o `config` já lido na ação e, em saída/chegada, as pessoas que
        `_detalhes_webhook` buscou, mesmo que ele falhe depois de lê-las (uma só leitura de
        `perfis` e uma só chamada à Admin API por ação). n8n desligado: nada é montado."""
        if not self._notificador.ativo:
            return
        evento = EVENTO_POR_ACAO[acao]
        detalhes: dict[str, Any] | None = None
        perfis: dict[str, dict[str, Any]] | None = None
        if acao in ACOES_COM_DETALHES:
            lidas: dict[str, Any] = {}
            try:
                detalhes, perfis = self._detalhes_webhook(atualizada, acao, config, lidas)
            except Exception as exc:  # noqa: BLE001 - nunca quebra a resposta
                # Só evento e tipo da exceção; sem exc_info (a mensagem pode ter PII).
                log.warning(
                    "n8n: detalhes indisponiveis evento=%s (%s)", evento, type(exc).__name__
                )
                detalhes = None
                perfis = lidas.get("pessoas")  # já lidas antes da falha: não relê
        contatos = self._contatos_webhook(atualizada, evento, config, perfis)
        resumo = self._resumo_webhook(atualizada, evento)
        if detalhes is None:
            self._entregar(evento, atualizada, contatos=contatos, resumo=resumo, blocos=blocos)
        else:
            self._entregar(
                evento, atualizada, detalhes, contatos=contatos, resumo=resumo, blocos=blocos
            )

    def _entregar(self, evento: str, *args: Any, **kwargs: Any) -> None:
        """Entrega ao notificador sem nunca quebrar a ação (o banco já gravou).

        Defesa em profundidade: o N8nWebhook já não lança, mas um notificador com defeito não
        pode virar 500. Log: só o nome do evento e o tipo da exceção (a mensagem pode ter PII)."""
        try:
            self._notificador.notificar(evento, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - best-effort após o commit
            log.warning("n8n: notificacao falhou evento=%s (%s)", evento, type(exc).__name__)

    def _notificar_motorista_alterado(
        self, anterior: str | None, atualizada: Requisicao, config: Configuracoes
    ) -> None:
        """`requisicao.motorista_alterado` após o commit da designação, troca ou remoção.

        `contatos.motorista` já é o NOVO motorista (None na remoção); o anterior não sai (A1,
        aprovada em 2026-11-16). n8n desligado: nada é montado."""
        if not self._notificador.ativo:
            return
        evento = EVENTO_MOTORISTA_ALTERADO
        novo = atualizada.get("motorista_id")
        tipo = "designado" if anterior is None else ("removido" if novo is None else "trocado")
        self._entregar(
            evento,
            atualizada,
            contatos=self._contatos_webhook(atualizada, evento, config),
            resumo=self._resumo_webhook(atualizada, evento),
            blocos={"motorista_alteracao": {"tipo": tipo, "status": atualizada.get("status")}},
        )

    def _resumo_webhook(self, req: Requisicao, evento: str) -> dict[str, Any] | None:
        """Bloco `resumo` de TODO evento de requisição (exceção LGPD aprovada em 2026-11-15).

        Usa o registro em memória quando ele tem os campos; senão relê a linha completa (visão
        reduzida sem `trajeto`/`hora_saida`). Best-effort: falhou, sai None (bloco omitido) e o
        evento segue. Log: só evento e tipo da exceção."""
        try:
            fonte: Requisicao | None = req
            if any(req.get(c) is None for c in CAMPOS_FONTE_RESUMO):
                fonte = self._repo.obter_requisicao_completa(req["id"])
            if fonte is None:
                raise LookupError("requisicao ausente")
            return montar_resumo_webhook(fonte)
        except Exception as exc:  # noqa: BLE001 - nunca quebra a ação
            log.warning("n8n: resumo indisponivel evento=%s (%s)", evento, type(exc).__name__)
            return None

    def _contatos_webhook(
        self,
        req: Requisicao,
        evento: str,
        config: Configuracoes | None = None,
        perfis: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Bloco `contatos` de TODO evento de requisição (exceção LGPD aprovada): id, nome,
        telefone e e-mail de login de solicitante, autorizador (`autorizado_por`) e motorista
        (só com o recurso ligado; desligado, a chave fica ausente). Best-effort: falhou, sai
        None e a ação segue.

        `config` e `perfis` (nome/telefone/email já lidos por `_detalhes_webhook`) são
        reaproveitados quando vierem; só faltando é que se lê do banco. Log: só evento e
        tipo da exceção."""
        try:
            config = config or self._repo.ler_configuracoes()
            papeis: dict[str, str | None] = {
                "solicitante": req.get("usuario_id"),
                "autorizador": req.get("autorizado_por"),
            }
            if config.motorista:
                papeis["motorista"] = req.get("motorista_id")
            ids = {v for v in papeis.values() if v}
            # `_detalhes_webhook` busca um superconjunto destes ids (mesmo `config`).
            dados = perfis
            if dados is None:
                dados = self._pessoas_webhook(ids, evento)
            return {papel: (_contato(pid, dados) if pid else None) for papel, pid in papeis.items()}
        except Exception as exc:  # noqa: BLE001 - nunca quebra a ação
            log.warning("n8n: contatos indisponiveis evento=%s (%s)", evento, type(exc).__name__)
            return None

    def _pessoas_webhook(self, ids: set[str], evento: str) -> dict[str, dict[str, Any]]:
        """id -> {nome, telefone, email} para o webhook: `perfis` + e-mail de login (Admin API).

        Uma só chamada a `emails_para_webhook` por ação (timeout curto, sem log interno). A
        Admin API é best-effort: falhou, estourou o tempo ou sem AuthAdmin, `email` fica None
        para todos e o resto segue. Log: só evento e tipo da
        exceção, nunca o e-mail."""
        if not ids:
            return {}
        perfis = self._repo.contatos_perfis(ids)
        emails: dict[str, str] = {}
        if self._auth is not None:
            try:
                emails = self._auth.emails_para_webhook(set(ids))
            except Exception as exc:  # noqa: BLE001 - nunca quebra a ação
                log.warning("n8n: emails indisponiveis evento=%s (%s)", evento, type(exc).__name__)
                emails = {}
        return {pid: {**(perfis.get(pid) or {}), "email": emails.get(pid)} for pid in ids}

    def _detalhes_webhook(
        self,
        req: Requisicao,
        acao: str,
        config: Configuracoes,
        lidas: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """Dados completos da viagem para o n8n (só saída e chegada). Recurso opcional desligado
        => campo ausente. Nunca inclui token, URL assinada nem caminho de Storage; e-mail só o
        de login nas pessoas (via `_contato`), nunca coluna `email` de requisição/veículo.

        Devolve também as pessoas lidas (id -> nome/telefone/email), reaproveitadas em
        `contatos` (uma só leitura de `perfis` e uma só chamada à Admin API por ação). Se
        `lidas` vier, as pessoas são guardadas nele logo após a leitura (chave `pessoas`), para
        o chamador reaproveitá-las caso uma leitura posterior falhe."""
        momento = "saida" if acao == "registrar_saida" else "chegada"
        checklists = self._repo.obter_checklists(req["id"]) if config.checklist else []
        checklist = next((c for c in checklists if c.get("momento") == momento), None)
        papeis = {
            "solicitante": req.get("usuario_id"),
            "autorizado_por": req.get("autorizado_por"),
            "saida_registrada_por": req.get("saida_registrada_por"),
            "chegada_registrada_por": req.get("chegada_registrada_por"),
        }
        if config.motorista:
            papeis["motorista"] = req.get("motorista_id")
        ids = {v for v in papeis.values() if v}
        if checklist and checklist.get("registrado_por"):
            ids.add(checklist["registrado_por"])
        contatos = self._pessoas_webhook(ids, EVENTO_POR_ACAO[acao])
        if lidas is not None:
            lidas["pessoas"] = contatos
        veiculo_id = req.get("veiculo_id")
        # Linhas INTEIRAS do banco (colunas futuras inclusas); a denylist é aplicada abaixo.
        linha = self._repo.obter_requisicao_completa(req["id"]) or req
        veiculo = (self._repo.obter_veiculo_completo(veiculo_id) if veiculo_id else None) or {}

        def pessoa(pid: str | None) -> dict[str, Any]:
            return _contato(pid, contatos) if pid else dict(PESSOA_VAZIA)

        # Recurso desligado: o valor gravado no banco também não sai dentro de `requisicao`.
        omitir: set[str] = set()
        if not config.quilometragem:
            omitir |= {"km_saida", "km_chegada", "km_percorrido"}
        if not config.motorista:
            omitir |= {"motorista_id", "motorista_alterado_por"}
        if not config.leitor_qr_veiculos:
            veiculo = {k: v for k, v in veiculo.items() if k != "codigo_publico"}
        detalhes: dict[str, Any] = {
            "momento": momento,
            "requisicao": filtrar_denylist_webhook(
                {k: v for k, v in linha.items() if k not in omitir}
            ),
            "veiculo": filtrar_denylist_webhook({"id": veiculo_id, "descricao": None, **veiculo}),
            **{papel: pessoa(pid) for papel, pid in papeis.items()},
            "saida_real_em": req.get("saida_real_em"),
            "chegada_real_em": req.get("chegada_real_em"),
        }
        if config.quilometragem:
            detalhes["km_saida"] = req.get("km_saida")
            detalhes["km_chegada"] = req.get("km_chegada")
            detalhes["km_percorrido"] = linha.get("km_percorrido", req.get("km_percorrido"))
        if config.motorista_localizacao:
            loc = next(
                (
                    x
                    for x in self._repo.listar_localizacoes(req["id"])
                    if x.get("momento") == momento
                ),
                None,
            )
            if loc is not None:
                detalhes["localizacao"] = filtrar_denylist_webhook(loc)
        if config.trajeto_mapa:
            trajeto = self._trajeto_webhook(req["id"], EVENTO_POR_ACAO[acao])
            if trajeto is not None:
                detalhes["trajeto_mapa"] = trajeto
                if config.chegada_prevista:
                    detalhes["chegada_prevista_em"] = chegada_prevista(
                        req.get("hora_saida"), req.get("saida_real_em"), trajeto["duracao_s"]
                    )
        if config.checklist and checklist is not None:
            detalhes["checklist"] = {
                "momento": momento,
                "combustivel": checklist.get("combustivel"),
                "avarias": checklist.get("avarias"),
                "descricao_avarias": checklist.get("descricao_avarias"),
                "registrado_por": pessoa(checklist.get("registrado_por")),
                "registrado_em": checklist.get("registrado_em"),
                "quantidade_fotos": len(checklist.get("fotos") or []),
            }
        return detalhes, contatos

    def _executar_motorista(
        self, acao: str, perfil: Perfil, req: Requisicao, corpo: Any, config: Configuracoes
    ) -> dict[str, Any]:
        """Saída/chegada pelo motorista: SEMPRE pela RPC `registrar_transicao_motorista`, que grava
        a localização e a transição na mesma transação (falhou uma, nenhuma persiste).

        Km e checklist seguem as mesmas validações do registro da equipe. Com a localização ligada,
        latitude e longitude são obrigatórias (sem exceção); desligada, são ignoradas.
        """
        # Localização é validada ANTES do aviso de km alto (409): o motorista corrige tudo o que é
        # erro de dado primeiro e só depois confirma o km, numa ida a menos ao servidor.
        km = self._km(acao, req, corpo, perfil, confirmar_km_alto=False)
        coordenadas = validar_localizacao(corpo) if config.motorista_localizacao else None
        if "km_chegada" in km:
            saida = km.get("km_saida", req.get("km_saida"))
            self._exigir_confirmacao_km_alto(km["km_chegada"] - int(saida or 0), corpo)
        momento = "saida" if acao == "registrar_saida" else "chegada"
        resultado = self._repo.registrar_transicao_motorista(
            requisicao_id=req["id"],
            momento=momento,
            ator_id=perfil.id,
            latitude=coordenadas.latitude if coordenadas else None,
            longitude=coordenadas.longitude if coordenadas else None,
            precisao_m=coordenadas.precisao_m if coordenadas else None,
            km_saida=km.get("km_saida"),
            km_chegada=km.get("km_chegada"),
        )
        atualizada = self._repo.obter_requisicao(req["id"])
        if atualizada is None or atualizada["status"] != resultado["status"]:
            raise TransicaoInvalida("A requisição foi alterada por outra pessoa. Atualize a tela.")
        self._notificar_acao(acao, atualizada, config)  # após o commit
        return self.apresentar(perfil, atualizada)

    @staticmethod
    def _motivo(acao: str, corpo: Any) -> str | None:
        """Negar e cancelar exigem `motivo` (texto aparado, até MAX_MOTIVO, quebra de linha
        permitida). Nas demais ações o campo é ignorado (None). O valor nunca vai a log."""
        verbo = ACOES_COM_MOTIVO.get(acao)
        if verbo is None:
            return None
        if corpo is not None and not isinstance(corpo, dict):
            raise RequisicaoInvalida(
                f"Envie um objeto JSON com o motivo para {verbo} a requisição.", campo="motivo"
            )
        dados = corpo or {}
        if dados.get("motivo") is not None and not isinstance(dados.get("motivo"), str):
            raise RequisicaoInvalida(
                f"O motivo para {verbo} a requisição deve ser texto.", campo="motivo"
            )
        # `_texto` só limpa e apara (sem teto): o limite é conferido abaixo com mensagem da ação.
        motivo = _texto(dados, "motivo", SEM_TETO, False, permitir_quebra=True)
        if motivo is None:
            raise RequisicaoInvalida(f"Informe o motivo para {verbo} a requisição.", campo="motivo")
        if len(motivo) > MAX_MOTIVO:
            raise RequisicaoInvalida(
                f"O motivo para {verbo} a requisição aceita no máximo {MAX_MOTIVO} caracteres.",
                campo="motivo",
            )
        return motivo

    def _motorista_na_autorizacao(
        self, acao: str, perfil: Perfil, corpo: Any, config: Configuracoes
    ) -> dict[str, str]:
        """Autorizar aceita `motorista_id` opcional. Recurso desligado: o campo é ignorado.

        `motorista_alterado_por` (o autorizador/admin do JWT) vai no MESMO UPDATE que muda
        `motorista_id`: o trigger do banco o exige (AG002) e o zera em seguida.
        """
        if acao != "autorizar" or not config.motorista:
            return {}
        if corpo is not None and not isinstance(corpo, dict):
            raise RequisicaoInvalida("Envie um objeto JSON.")
        escolhido = None if corpo is None else corpo.get("motorista_id")
        if escolhido is None:
            escolhido = self.motorista_padrao()  # exatamente 1 motorista ativo, senão None
            if escolhido is None:
                return {}
            return {"motorista_id": escolhido, "motorista_alterado_por": perfil.id}
        return {
            "motorista_id": self.validar_motorista(escolhido),
            "motorista_alterado_por": perfil.id,
        }

    def motorista_padrao(self) -> str | None:
        """Id do único motorista ATIVO, ou None (nenhum ou mais de um: o autorizador escolhe)."""
        return self.seletor_motoristas()[1]

    def _exigir_checklist(self, acao: str, req: Requisicao) -> None:
        """Recurso ligado: o checklist do momento precisa existir antes da saída/chegada.

        Desligado: nada é exigido. Viagem já em uso sem checklist de saída: a chegada só exige
        o de chegada (o banco repete a regra: AG013).
        """
        momento = {"registrar_saida": "saida", "registrar_chegada": "chegada"}.get(acao)
        if momento is None or not self._repo.ler_configuracoes().checklist:
            return
        if momento not in self._repo.momentos_checklist({req["id"]}).get(req["id"], set()):
            rotulo = "saída" if momento == "saida" else "chegada"
            raise ChecklistObrigatorio(
                f"O checklist de {rotulo} é obrigatório antes de registrar a {rotulo}."
            )

    def _km(
        self,
        acao: str,
        req: Requisicao,
        corpo: Any,
        perfil: Perfil,
        *,
        confirmar_km_alto: bool = True,
    ) -> dict[str, int]:
        """Km da transição. Recurso desligado: o corpo é ignorado (nada gravado, sem erro).

        `confirmar_km_alto=False`: o chamador exige a confirmação de km alto depois das demais
        validações (fluxo do motorista, que valida a localização antes).

        Ligado: saída exige `km_saida`; chegada exige `km_chegada` e, se a saída ficou sem km
        (recurso ligado com a viagem em curso), também `km_saida`. Km já gravado é imutável:
        um `km_saida` enviado na chegada é ignorado quando a saída já o tem.
        """
        if acao not in {"registrar_saida", "registrar_chegada"}:
            return {}
        if not self._pede_km(perfil, self._repo.ler_configuracoes()):
            return {}  # perfil sem a flag de km dele (ex.: `motorista_km`): o corpo é ignorado
        if corpo is None:
            corpo = {}
        if not isinstance(corpo, dict):
            raise RequisicaoInvalida("Envie um objeto JSON.")
        if acao == "registrar_saida":
            return {"km_saida": validar_km(corpo.get("km_saida"), "km_saida")}
        saida = req.get("km_saida")
        extra: dict[str, int] = {}
        if saida is None:
            if corpo.get("km_saida") is None or corpo.get("km_chegada") is None:
                raise RequisicaoInvalida(
                    "A saída desta viagem foi registrada sem km. Envie km_saida e km_chegada "
                    "juntos ao registrar a chegada."
                )
            saida = extra["km_saida"] = validar_km(corpo.get("km_saida"), "km_saida")
        chegada = validar_km(corpo.get("km_chegada"), "km_chegada")
        if chegada < saida:
            raise RequisicaoInvalida("O km de chegada não pode ser menor que o km de saída.")
        if confirmar_km_alto:
            self._exigir_confirmacao_km_alto(chegada - saida, corpo)
        return {**extra, "km_chegada": chegada}

    @staticmethod
    def _exigir_confirmacao_km_alto(distancia: int, corpo: dict[str, Any]) -> None:
        """Distância acima de KM_LIMITE_CONFIRMACAO só grava com `confirmar_km_alto: true`
        (booleano JSON). Até o limite a flag é ignorada. Nada sobre a confirmação é gravado."""
        if distancia <= KM_LIMITE_CONFIRMACAO:
            return
        confirmar = corpo.get("confirmar_km_alto")
        if confirmar is not None and not isinstance(confirmar, bool):
            raise RequisicaoInvalida(
                "O campo 'confirmar_km_alto' deve ser verdadeiro ou falso.",
                campo="confirmar_km_alto",
            )
        if confirmar is True:
            return
        raise KmAltoConfirmar(
            f"A distância percorrida será de {_milhar(distancia)} km, acima do limite de "
            f"{_milhar(KM_LIMITE_CONFIRMACAO)} km. Confira a quilometragem de chegada. "
            "Se estiver correta, confirme para registrar.",
            extras={"distancia_km": distancia, "limite_km": KM_LIMITE_CONFIRMACAO},
        )

    def _mensagem_negada(self, acao: str, perfil: Perfil, req: Requisicao) -> str:
        if (
            acao in {"autorizar", "negar"}
            and perfil.role in STAFF
            and req["usuario_id"] == perfil.id
        ):
            return "Você não pode decidir sobre a sua própria requisição."
        if acao == "cancelar" and perfil.role != "vigilante":
            return "Você só pode cancelar a sua própria requisição enquanto estiver solicitada."
        return "Você não tem permissão para esta ação."
