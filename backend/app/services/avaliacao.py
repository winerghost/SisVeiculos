"""Avaliação da viagem (recurso `avaliacao_viagem`): quem avalia, quem vê e validação do corpo.

O banco reconfere dono, conclusão, prazo e flag (RPC `avaliar_viagem`). O comentário é texto livre:
nunca vai a log, n8n, IA, relatórios, calendário nem push.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.errors import RequisicaoInvalida
from app.modelos import Perfil, Requisicao
from app.services.validacao import limpar_texto

PRAZO = timedelta(days=7)  # a partir da chegada registrada (espelha o gatilho do banco)
MAX_COMENTARIO = 300
PAPEIS_EQUIPE = ("autorizador", "admin")
CAMPOS_AVALIACAO = ("nota", "comentario", "registrada_em")

MSG_DESLIGADA = "A avaliação da viagem está desligada em Configurações."
MSG_SO_DONO = "Só quem solicitou a viagem pode avaliá-la."
MSG_NAO_CONCLUIDA = "Só é possível avaliar uma viagem concluída."
MSG_PRAZO = "O prazo para avaliar esta viagem terminou."
MSG_DUPLICADA = "Esta viagem já foi avaliada."
MSG_NOTA = "Informe uma nota de 1 a 5."
MSG_COMENTARIO = f"O comentário deve ter até {MAX_COMENTARIO} caracteres."


def prazo_final(req: Requisicao) -> datetime | None:
    """Último instante para avaliar; None se a viagem não está concluída ou a data é inválida."""
    bruto = req.get("chegada_real_em")
    if req.get("status") != "concluida" or not isinstance(bruto, str):
        return None
    try:
        chegada = datetime.fromisoformat(bruto)
    except ValueError:
        return None
    return chegada + PRAZO if chegada.tzinfo else None


def pode_ver(perfil: Perfil, req: Requisicao) -> bool:
    """O solicitante vê a própria; autorizador e admin veem as demais, menos as das viagens em
    que são o motorista (o motorista da viagem nunca vê)."""
    if req.get("usuario_id") == perfil.id:
        return True
    return perfil.role in PAPEIS_EQUIPE and req.get("motorista_id") != perfil.id


def validar_corpo(corpo: Any) -> tuple[int, str | None]:
    """(nota, comentário limpo ou None). Mensagens fixas: nunca ecoam o texto digitado."""
    if not isinstance(corpo, dict) or not set(corpo) <= {"nota", "comentario"}:
        raise RequisicaoInvalida("Envie um objeto JSON apenas com 'nota' e 'comentario'.")
    nota = corpo.get("nota")
    if type(nota) is not int or not 1 <= nota <= 5:  # bool não vale
        raise RequisicaoInvalida(MSG_NOTA, campo="nota")
    bruto = corpo.get("comentario")
    if bruto is None:
        return nota, None
    if not isinstance(bruto, str):
        raise RequisicaoInvalida(MSG_COMENTARIO, campo="comentario")
    texto = limpar_texto(bruto, permitir_quebra=True).strip()
    if len(texto) > MAX_COMENTARIO:
        raise RequisicaoInvalida(MSG_COMENTARIO, campo="comentario")
    return nota, texto or None
