"""Tipos de domínio compartilhados."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Role = Literal["solicitante", "autorizador", "admin", "motorista", "vigilante"]
Status = Literal["solicitada", "autorizada", "em_uso", "concluida", "negada", "cancelada"]

ESTADOS_ABERTOS: frozenset[str] = frozenset({"solicitada", "autorizada", "em_uso"})
UNIDADES_ORDEM: tuple[str, ...] = ("PU", "PF", "CJU", "UEA")  # fonte única das unidades
UNIDADES: frozenset[str] = frozenset(UNIDADES_ORDEM)

Requisicao = dict[str, Any]


@dataclass(frozen=True)
class Perfil:
    """Perfil lido de `perfis` no servidor. Role e ativo nunca vêm do cliente."""

    id: str
    nome: str
    unidade: str
    role: Role
    ativo: bool


@dataclass(frozen=True)
class Configuracoes:
    """Recursos opcionais. Tudo desligado por padrão (espelha o banco)."""

    quilometragem: bool = False
    abastecimento_manutencao: bool = False
    checklist: bool = False
    mfa: bool = False
    relatorio_email: bool = False
    relatorio_whatsapp: bool = False
    notificacao_email_criticos: bool = False
    motorista: bool = False
    motorista_registra: bool = False  # exige `motorista`
    motorista_localizacao: bool = False  # exige `motorista_registra`
    vigilante_km: bool = False  # exige `quilometragem`
    autorizador_decide_propria: bool = False  # staff decide a própria requisição
    autorizador_km: bool = False  # exige `quilometragem`; staff lança km
    motorista_km: bool = False  # exige `quilometragem` e `motorista_registra`
    notificacao_push: bool = False  # Web Push: avisos genéricos (exige VAPID no servidor)
    indicador_conectividade: bool = False  # indicador de conexão (internet e Flask)
    feedback_tatil: bool = False  # vibração curta (Vibration API)
    leitor_qr_veiculos: bool = False  # leitor de QR que só identifica o veículo
    voz_campos: bool = False  # ditado por voz (Web Speech API)
    passkeys: bool = False  # WebAuthn: reautenticação/fator adicional
    compartilhar_imagem: bool = False  # PNG da requisição gerado no aparelho (LGPD)
    trajeto_mapa: bool = False  # trajeto escolhido no mapa (LGPD; exige chave no servidor)
    chegada_prevista: bool = False  # previsão de chegada ao destino (exige `trajeto_mapa`)
    avaliacao_viagem: bool = False  # o solicitante avalia a viagem concluída
    comunicacao_requisicao: bool = False  # mensagens dentro da requisição (LGPD)

    def como_dict(self) -> dict[str, bool]:
        return {
            "quilometragem": self.quilometragem,
            "abastecimento_manutencao": self.abastecimento_manutencao,
            "checklist": self.checklist,
            "mfa": self.mfa,
            "relatorio_email": self.relatorio_email,
            "relatorio_whatsapp": self.relatorio_whatsapp,
            "notificacao_email_criticos": self.notificacao_email_criticos,
            "motorista": self.motorista,
            "motorista_registra": self.motorista_registra,
            "motorista_localizacao": self.motorista_localizacao,
            "vigilante_km": self.vigilante_km,
            "autorizador_decide_propria": self.autorizador_decide_propria,
            "autorizador_km": self.autorizador_km,
            "motorista_km": self.motorista_km,
            "notificacao_push": self.notificacao_push,
            "indicador_conectividade": self.indicador_conectividade,
            "feedback_tatil": self.feedback_tatil,
            "leitor_qr_veiculos": self.leitor_qr_veiculos,
            "voz_campos": self.voz_campos,
            "passkeys": self.passkeys,
            "compartilhar_imagem": self.compartilhar_imagem,
            "trajeto_mapa": self.trajeto_mapa,
            "chegada_prevista": self.chegada_prevista,
            "avaliacao_viagem": self.avaliacao_viagem,
            "comunicacao_requisicao": self.comunicacao_requisicao,
        }
