"""Chegada prevista ao destino (recurso `chegada_prevista`): calculada na leitura, nunca gravada.

Informativa: não reserva nem bloqueia o veículo e não há situação de atraso (decisão do dono em
29/11/2026), pois o sistema só registra a chegada na volta.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

# Estados em que a previsão aparece na tela; antes da autorização e depois da chegada não há.
ESTADOS_COM_PREVISAO = frozenset({"autorizada", "em_uso"})


def chegada_prevista(hora_saida: Any, saida_real_em: Any, duracao_s: int | None) -> str | None:
    """ISO 8601 em UTC: saída real (ou, sem ela, a prevista) mais a duração da rota. None sem
    duração ou com data ausente, inválida ou sem fuso."""
    base = saida_real_em or hora_saida
    if duracao_s is None or not base:
        return None
    try:
        saida = base if isinstance(base, datetime) else datetime.fromisoformat(str(base))
    except ValueError:
        return None
    if saida.tzinfo is None:
        return None
    return (saida + timedelta(seconds=duracao_s)).astimezone(UTC).isoformat()
