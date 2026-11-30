"""Fake das RPCs de mensagens da requisição, sobre o RepoMemoria.

Emula só o contrato usado pelo backend: flag (AG066), requisição inexistente (AG067), estado
(AG068), dupla ocultação (AG069), ordem crescente, teto de 200 e texto nulo quando oculta. O
recorte do motorista "desde a designação" é do banco e não é reproduzido aqui.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from tests.fakes_admin import erro_db


class MensagensMemoria:
    """Mixin do RepoMemoria."""

    def _init_mensagens(self) -> None:
        self.mensagens: list[dict[str, Any]] = []
        self.chamadas_listar_mensagens: list[tuple[str, str]] = []

    def _exigir_mensagens(self) -> None:
        if not self.config.comunicacao_requisicao:
            raise erro_db("AG066", "Recurso desligado.")

    def enviar_mensagem(self, requisicao_id: str, autor_id: str, texto: str) -> None:
        self._exigir_mensagens()
        req = self.requisicoes.get(requisicao_id)
        if req is None:
            raise erro_db("AG067", "Requisição não encontrada.")
        if req["status"] not in ("solicitada", "autorizada", "em_uso"):
            raise erro_db("AG068", "Requisição encerrada.")
        self.mensagens.append(
            {
                "id": str(uuid.uuid4()),
                "requisicao_id": requisicao_id,
                "autor_id": autor_id,
                "texto": texto,
                "oculta": False,
                "enviada_em": datetime.now(UTC).isoformat(),
            }
        )

    def listar_mensagens(self, requisicao_id: str, usuario_id: str) -> list[dict[str, Any]]:
        self._exigir_mensagens()
        self.chamadas_listar_mensagens.append((requisicao_id, usuario_id))
        linhas = [m for m in self.mensagens if m["requisicao_id"] == requisicao_id][-200:]
        return [
            {
                **{c: m[c] for c in ("id", "autor_id", "oculta", "enviada_em")},
                "texto": None if m["oculta"] else m["texto"],
            }
            for m in linhas
        ]

    def ocultar_mensagem(self, mensagem_id: str, admin_id: str) -> str:
        self._exigir_mensagens()
        admin = self.perfis.get(admin_id)
        if admin is None or admin.role != "admin" or not admin.ativo:
            raise erro_db("AG002", "Sem permissão.")
        for m in self.mensagens:
            if m["id"] == mensagem_id:
                if m["oculta"]:
                    raise erro_db("AG069", "Mensagem já ocultada.")
                m["oculta"] = True
                return str(m["requisicao_id"])
        raise erro_db("AG067", "Mensagem não encontrada.")
