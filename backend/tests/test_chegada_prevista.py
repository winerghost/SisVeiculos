"""Chegada prevista ao destino: cálculo, flag, permissões, webhook e repositório (sem rede)."""

# ruff: noqa: F811 - fixtures importadas de outro módulo de teste
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.repositorios.supabase_repo import SupabaseRepositorio
from app.services.chegada import chegada_prevista
from tests.test_requisicoes import acao, criar
from tests.test_trajeto_mapa_requisicao import (  # noqa: F401 - fixtures reutilizadas
    MAPA,
    _ate_chegada,
    app_n,
    grav,
    prov,
)

CAMPO = "chegada_prevista_em"
DURACAO = timedelta(seconds=1500)  # duração da rota do provedor falso


def _data(valor: str) -> datetime:
    return datetime.fromisoformat(valor)


@pytest.mark.parametrize(
    ("prevista", "real", "duracao", "esperado"),
    [
        ("2026-11-29T10:00:00-03:00", None, 1500, "2026-11-29T13:25:00+00:00"),
        ("2026-11-29T10:00:00+00:00", "2026-11-29T11:00:00+00:00", 60, "2026-11-29T11:01:00+00:00"),
        ("2026-11-29T23:50:00+00:00", None, 1200, "2026-11-30T00:10:00+00:00"),
        ("2026-11-29T10:00:00+00:00", None, None, None),
        (None, None, 60, None),
        ("2026-11-29T10:00:00", None, 60, None),  # sem fuso
        ("ontem", None, 60, None),
    ],
)
def test_calculo(
    prevista: str | None, real: str | None, duracao: int | None, esperado: Any
) -> None:
    assert chegada_prevista(prevista, real, duracao) == esperado


def _ligar(repo, ligada: bool = True) -> None:  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, chegada_prevista=ligada)


def _ler(client, auth, perfil, rid) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(perfil.id))
    assert r.status_code == 200
    return r.get_json()


def test_so_em_autorizada_e_em_uso(client, auth, repo, c, prov) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo)
    j = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()
    assert j[CAMPO] is None  # solicitada
    rid = j["id"]

    j = acao(client, auth, c.aut, rid, "autorizar").get_json()
    assert _data(j[CAMPO]) == _data(j["hora_saida"]) + DURACAO

    j = acao(client, auth, c.aut, rid, "saida").get_json()
    assert _data(j[CAMPO]) == _data(j["saida_real_em"]) + DURACAO

    assert acao(client, auth, c.aut, rid, "chegada").get_json()[CAMPO] is None  # concluída


def test_aparece_na_lista_com_uma_consulta(client, auth, repo, c, prov, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo)
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    acao(client, auth, c.aut, rid, "autorizar")
    original, chamadas = repo.duracoes_trajetos, []

    def contar(ids: set[str]) -> dict[str, int]:
        chamadas.append(ids)
        return original(ids)

    monkeypatch.setattr(repo, "duracoes_trajetos", contar)
    itens = client.get("/api/requisicoes", headers=auth(c.aut.id)).get_json()["itens"]
    assert [i[CAMPO] is not None for i in itens] == [True]
    assert chamadas == [{rid}]


@pytest.mark.parametrize("caso", ["desligada", "mapa_desligado", "sem_trajeto", "falha"])
def test_null_sem_previsao(client, auth, repo, c, prov, monkeypatch, caso) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo)
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    acao(client, auth, c.aut, rid, "autorizar")
    if caso == "desligada":
        _ligar(repo, False)
    elif caso == "mapa_desligado":
        repo.config = replace(repo.config, trajeto_mapa=False)
    elif caso == "sem_trajeto":
        repo.trajetos.clear()
    else:

        def quebra(_ids: set[str]) -> dict[str, int]:
            raise RuntimeError("falha")

        monkeypatch.setattr(repo, "duracoes_trajetos", quebra)
    assert _ler(client, auth, c.aut, rid)[CAMPO] is None


def test_anti_idor(client, auth, repo, c, prov) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo)
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    acao(client, auth, c.aut, rid, "autorizar")
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(c.outro.id))
    assert r.status_code == 404 and CAMPO not in r.get_data(as_text=True)
    assert _ler(client, auth, c.sol, rid)[CAMPO] is not None


@pytest.mark.parametrize("ligada", [True, False])
def test_webhook_em_saida_e_chegada(app_n, auth, repo, c, grav, ligada) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo, ligada)
    _ate_chegada(app_n.test_client(), auth, c, trajeto_mapa=MAPA)
    por_evento = dict(grav.detalhes)
    for evento in ("requisicao.saida", "requisicao.chegada"):
        detalhes = por_evento[evento]
        assert detalhes is not None
        if ligada:
            assert _data(detalhes[CAMPO]) == _data(detalhes["saida_real_em"]) + DURACAO
        else:
            assert CAMPO not in detalhes


def test_webhook_sem_trajeto_nao_leva_previsao(app_n, auth, repo, c, grav) -> None:  # type: ignore[no-untyped-def]
    _ligar(repo)
    client = app_n.test_client()
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    repo.trajetos.clear()
    acao(client, auth, c.aut, rid, "autorizar")
    assert acao(client, auth, c.aut, rid, "saida").status_code == 200
    detalhes = grav.detalhes[-1][1]
    assert detalhes is not None and CAMPO not in detalhes


def test_repositorio_le_so_a_duracao() -> None:
    cliente = MagicMock()
    tabela = cliente.table.return_value
    tabela.select.return_value.in_.return_value.execute.return_value.data = [
        {"requisicao_id": "a", "duracao_s": 60}
    ]
    repo = SupabaseRepositorio.__new__(SupabaseRepositorio)
    repo._c = cliente
    assert repo.duracoes_trajetos({"a", "b"}) == {"a": 60}
    tabela.select.assert_called_once_with("requisicao_id,duracao_s")
    tabela.select.return_value.in_.assert_called_once_with("requisicao_id", ["a", "b"])
    cliente.reset_mock()
    assert repo.duracoes_trajetos(set()) == {}
    cliente.table.assert_not_called()


def test_exige_trajeto_mapa(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    r = client.put(
        "/api/admin/configuracoes",
        json={"chegada_prevista": True},
        headers=auth(c.adm.id),
    )
    assert r.status_code == 409, r.get_json()
    assert "Trajeto no mapa" in r.get_json()["erro"]["mensagem"]
    assert repo.config.chegada_prevista is False
