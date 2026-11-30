"""Mensagens dentro da requisição (recurso `comunicacao_requisicao`).

Participam o solicitante dono, a equipe (autorizador e admin) e o motorista designado atual; o
vigilante fica fora. O banco reconfere acesso, estado e flag (RPCs `enviar_mensagem`,
`listar_mensagens` e `ocultar_mensagem`) e entrega ao motorista só o que veio desde a designação.

LGPD: o texto é livre e nunca vai a log, auditoria, n8n, push, IA, relatórios, calendário nem
mensagem de erro.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.errors import (
    Conflito,
    NaoEncontrado,
    RecursoDesligado,
    RequisicaoInvalida,
    SemPermissao,
)
from app.modelos import Configuracoes, Perfil, Requisicao
from app.services.validacao import limpar_texto, validar_uuid

if TYPE_CHECKING:
    from app.repositorios.base import Repositorio
    from app.services.requisicoes import ServicoRequisicoes

PAPEIS_EQUIPE = ("autorizador", "admin")
ESTADOS_ENVIO = ("solicitada", "autorizada", "em_uso")  # depois disso, só leitura
MAX_TEXTO = 500
CAMPOS_MENSAGEM = ("id", "autor_id", "texto", "oculta", "enviada_em")

PAPEL_SOLICITANTE = "Solicitante"
PAPEL_MOTORISTA = "Motorista"
PAPEL_EQUIPE = "Equipe"

MSG_DESLIGADA = "As mensagens da requisição estão desligadas em Configurações."
MSG_REQUISICAO = "Requisição não encontrada."
MSG_MENSAGEM = "Mensagem não encontrada."
MSG_ENCERRADA = "A requisição foi encerrada: as mensagens ficam disponíveis só para leitura."
MSG_JA_OCULTADA = "Esta mensagem já foi ocultada."
MSG_TEXTO = f"Escreva uma mensagem de 1 a {MAX_TEXTO} caracteres."


def pode_participar(perfil: Perfil, req: Requisicao, config: Configuracoes) -> bool:
    if perfil.role == "vigilante":
        return False
    if perfil.role in PAPEIS_EQUIPE:
        return True
    if perfil.role == "motorista":
        return config.motorista and req.get("motorista_id") == perfil.id
    return req.get("usuario_id") == perfil.id


def validar_corpo(corpo: Any) -> str:
    """Texto limpo. Mensagens de erro fixas: nunca ecoam o que foi digitado."""
    if not isinstance(corpo, dict) or set(corpo) != {"texto"}:
        raise RequisicaoInvalida("Envie um objeto JSON apenas com 'texto'.")
    bruto = corpo["texto"]
    if not isinstance(bruto, str):
        raise RequisicaoInvalida(MSG_TEXTO, "mensagem_invalida", campo="texto")
    texto = limpar_texto(bruto, permitir_quebra=True).strip()
    if not 1 <= len(texto) <= MAX_TEXTO:
        raise RequisicaoInvalida(MSG_TEXTO, "mensagem_invalida", campo="texto")
    return texto


class ServicoMensagens:
    def __init__(self, repo: Repositorio, requisicoes: ServicoRequisicoes) -> None:
        self._repo = repo
        self._requisicoes = requisicoes

    def listar(self, perfil: Perfil, requisicao_id: str) -> dict[str, Any]:
        return self._montar(perfil, self._acessar(perfil, requisicao_id))

    def enviar(self, perfil: Perfil, requisicao_id: str, corpo: Any) -> dict[str, Any]:
        req = self._acessar(perfil, requisicao_id)
        if req["status"] not in ESTADOS_ENVIO:
            raise Conflito(MSG_ENCERRADA, "requisicao_encerrada")
        self._repo.enviar_mensagem(req["id"], perfil.id, validar_corpo(corpo))
        return self._montar(perfil, req)

    def ocultar(self, perfil: Perfil, mensagem_id: str) -> dict[str, Any]:
        self._exigir_ligado()
        if perfil.role != "admin":
            raise SemPermissao("Você não tem permissão para esta ação.")
        mid = validar_uuid(mensagem_id)
        try:
            requisicao_id = self._repo.ocultar_mensagem(mid, perfil.id)
        except NaoEncontrado:
            raise NaoEncontrado(MSG_MENSAGEM) from None
        return self._montar(perfil, self._requisicoes.obter(perfil, requisicao_id))

    def _exigir_ligado(self) -> Configuracoes:
        config = self._repo.ler_configuracoes()
        if not config.comunicacao_requisicao:
            raise RecursoDesligado(MSG_DESLIGADA)
        return config

    def _acessar(self, perfil: Perfil, requisicao_id: str) -> Requisicao:
        """Flag, anti-IDOR (`obter`) e participação. Quem não participa recebe 404."""
        config = self._exigir_ligado()
        req = self._requisicoes.obter(perfil, requisicao_id)
        if not pode_participar(perfil, req, config):
            raise NaoEncontrado(MSG_REQUISICAO)
        return req

    def _montar(self, perfil: Perfil, req: Requisicao) -> dict[str, Any]:
        linhas = self._repo.listar_mensagens(req["id"], perfil.id)
        equipe = perfil.role in PAPEIS_EQUIPE
        autores = {m["autor_id"] for m in linhas}
        papeis = {a: self._papel(a, req) for a in autores}
        # Fora da equipe só o próprio nome é consultado (minimização).
        visiveis = autores if equipe else autores & {perfil.id}
        nomes = self._repo.nomes_perfis(visiveis) if visiveis else {}
        mensagens = [
            {
                "id": m["id"],
                "autor": {
                    "papel": papeis[m["autor_id"]],
                    **({"nome": nomes[m["autor_id"]]} if nomes.get(m["autor_id"]) else {}),
                },
                "minha": m["autor_id"] == perfil.id,
                "texto": None if m["oculta"] else m["texto"],
                "oculta": bool(m["oculta"]),
                "enviada_em": m["enviada_em"],
                "acoes_permitidas": (
                    ["ocultar"] if perfil.role == "admin" and not m["oculta"] else []
                ),
            }
            for m in linhas
        ]
        return {
            "mensagens": mensagens,
            "acoes_permitidas": ["enviar"] if req["status"] in ESTADOS_ENVIO else [],
        }

    def _papel(self, autor_id: str, req: Requisicao) -> str:
        """Papel do autor nesta requisição; cobre o motorista anterior, já substituído."""
        if autor_id == req.get("usuario_id"):
            return PAPEL_SOLICITANTE
        if autor_id == req.get("motorista_id"):
            return PAPEL_MOTORISTA
        autor = self._repo.obter_perfil(autor_id)
        return PAPEL_MOTORISTA if autor and autor.role == "motorista" else PAPEL_EQUIPE
