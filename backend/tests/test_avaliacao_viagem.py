"""Avaliação da viagem: flag, dono, estado, prazo, validação, visibilidade, concorrência e
repositório (sem rede)."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from postgrest.exceptions import APIError

from app.repositorios.supabase_repo import SupabaseRepositorio, traduzir_erro_banco
from tests.test_requisicoes import acao, criar

SEGREDO = "texto-do-comentario-que-nao-pode-vazar"


@pytest.fixture(autouse=True)
def _ligada(repo):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, avaliacao_viagem=True)


def _concluir(client, auth, c) -> str:  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    for nome in ("autorizar", "saida", "chegada"):
        r = acao(client, auth, c.aut, rid, nome)
        assert r.status_code == 200, r.get_json()
    return rid


def _avaliar(client, auth, perfil, rid, corpo: Any = None):  # type: ignore[no-untyped-def]
    corpo = {"nota": 4, "comentario": SEGREDO} if corpo is None else corpo
    return client.post(f"/api/requisicoes/{rid}/avaliacao", json=corpo, headers=auth(perfil.id))


def _ler(client, auth, perfil, rid) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(perfil.id))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_dono_avalia_uma_vez(client, auth, repo, c, caplog) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    rid = _concluir(client, auth, c)
    antes = _ler(client, auth, c.sol, rid)
    assert "avaliar_viagem" in antes["acoes_permitidas"]
    assert antes["grupos_acao"]["solicitar"] == ["avaliar_viagem"]
    assert antes["avaliacao"] is None
    chegada = datetime.fromisoformat(antes["chegada_real_em"])
    assert datetime.fromisoformat(antes["avaliacao_ate"]) == chegada + timedelta(days=7)

    r = _avaliar(client, auth, c.sol, rid)
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert (j["avaliacao"]["nota"], j["avaliacao"]["comentario"]) == (4, SEGREDO)
    assert "avaliar_viagem" not in j["acoes_permitidas"] and j["avaliacao_ate"] is None

    r = _avaliar(client, auth, c.sol, rid, {"nota": 1})
    assert r.status_code == 409 and r.get_json()["erro"]["codigo"] == "viagem_ja_avaliada"
    assert repo.avaliacoes[rid]["nota"] == 4

    eventos = repo.eventos_de("viagem_avaliada")
    assert len(eventos) == 1 and SEGREDO not in str(eventos)
    assert SEGREDO not in caplog.text


def test_listas_nao_levam_avaliacao(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    _avaliar(client, auth, c.sol, rid)
    for perfil in (c.sol, c.aut):
        r = client.get("/api/requisicoes", headers=auth(perfil.id))
        item = r.get_json()["itens"][0]
        assert item["avaliacao"] is None and item["avaliacao_ate"] is None
        assert "avaliar_viagem" not in item["acoes_permitidas"]
        assert SEGREDO not in r.get_data(as_text=True)


@pytest.mark.parametrize("quem", ["aut", "adm"])
def test_equipe_ve_mas_nao_avalia(client, auth, c, quem) -> None:  # type: ignore[no-untyped-def]
    perfil = getattr(c, quem)
    rid = _concluir(client, auth, c)
    antes = _ler(client, auth, perfil, rid)
    assert antes["avaliacao"] is None and "avaliar_viagem" not in antes["acoes_permitidas"]
    r = _avaliar(client, auth, perfil, rid)
    assert r.status_code == 403
    _avaliar(client, auth, c.sol, rid)
    assert _ler(client, auth, perfil, rid)["avaliacao"]["comentario"] == SEGREDO


def test_motorista_da_viagem_nunca_ve(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    _avaliar(client, auth, c.sol, rid)
    repo.requisicoes[rid]["motorista_id"] = c.aut.id  # equipe que dirigiu a própria viagem
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(c.aut.id))
    assert r.get_json()["avaliacao"] is None and SEGREDO not in r.get_data(as_text=True)
    assert _ler(client, auth, c.adm, rid)["avaliacao"] is not None


def test_alheio_recebe_404(client, auth, c) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    assert _avaliar(client, auth, c.outro, rid).status_code == 404
    assert client.post(f"/api/requisicoes/{rid}/avaliacao", json={"nota": 5}).status_code == 401


def test_desligada_recusa_e_esconde_sem_apagar(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    _avaliar(client, auth, c.sol, rid)
    repo.config = replace(repo.config, avaliacao_viagem=False)
    r = _avaliar(client, auth, c.sol, rid)
    assert r.status_code == 404 and r.get_json()["erro"]["codigo"] == "recurso_desligado"
    j = _ler(client, auth, c.sol, rid)
    assert j["avaliacao"] is None and "avaliar_viagem" not in j["acoes_permitidas"]
    assert rid in repo.avaliacoes


def test_nao_concluida(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    r = _avaliar(client, auth, c.sol, rid)
    assert r.status_code == 409 and r.get_json()["erro"]["codigo"] == "transicao_invalida"
    assert "avaliar_viagem" not in _ler(client, auth, c.sol, rid)["acoes_permitidas"]
    assert not repo.avaliacoes


@pytest.mark.parametrize(("dias", "status"), [(6.99, 201), (7.01, 409)])
def test_prazo_de_7_dias(client, auth, repo, c, dias, status) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    repo.requisicoes[rid]["chegada_real_em"] = (
        datetime.now(UTC) - timedelta(days=dias)
    ).isoformat()
    oferecida = "avaliar_viagem" in _ler(client, auth, c.sol, rid)["acoes_permitidas"]
    assert oferecida is (status == 201)
    r = _avaliar(client, auth, c.sol, rid)
    assert r.status_code == status, r.get_json()
    if status == 409:
        assert r.get_json()["erro"]["codigo"] == "avaliacao_prazo_encerrado"


@pytest.mark.parametrize(
    "corpo",
    [
        {},
        {"nota": 0},
        {"nota": 6},
        {"nota": "5"},
        {"nota": 4.5},
        {"nota": True},
        {"nota": 5, "usuario_id": "x"},
        {"nota": 5, "comentario": 10},
        {"nota": 5, "comentario": "a" * 301},
        [5],
    ],
    ids=["vazio", "zero", "seis", "texto", "decimal", "bool", "extra", "tipo", "longo", "lista"],
)
def test_corpo_invalido(client, auth, repo, c, corpo) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    r = _avaliar(client, auth, c.sol, rid, corpo)
    assert r.status_code == 400, r.get_json()
    assert "aaaa" not in r.get_data(as_text=True) and not repo.avaliacoes


@pytest.mark.parametrize(
    ("enviado", "gravado"),
    [
        (None, None),
        ("   ", None),
        ("  bom\r\nveículo\x00​  ", "bom\nveículo"),
        ("a" * 300, "a" * 300),
        ("\u2028bom\u2028carro\u2029limpo\u2029", "bom\ncarro\nlimpo"),
        ("\u2028\u2029", None),
    ],
    ids=["ausente", "espacos", "limpeza", "limite", "separadores", "so_separadores"],
)
def test_comentario_limpo(client, auth, repo, c, enviado, gravado) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)
    r = _avaliar(client, auth, c.sol, rid, {"nota": 5, "comentario": enviado})
    assert r.status_code == 201, r.get_json()
    assert repo.avaliacoes[rid]["comentario"] == gravado


def test_duas_simultaneas_so_uma_persiste(app, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(app.test_client(), auth, c)
    cabecalho = auth(c.sol.id)

    def enviar(nota: int) -> int:
        return (
            app.test_client()
            .post(f"/api/requisicoes/{rid}/avaliacao", json={"nota": nota}, headers=cabecalho)
            .status_code
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(enviar, [2, 5])) == [201, 409]
    assert len(repo.eventos_de("viagem_avaliada")) == 1


def test_falha_na_leitura_nao_derruba_o_detalhe(client, auth, repo, c, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    rid = _concluir(client, auth, c)

    def quebra(_rid: str) -> None:
        raise RuntimeError("falha")

    monkeypatch.setattr(repo, "obter_avaliacao", quebra)
    j = _ler(client, auth, c.sol, rid)
    assert j["avaliacao"] is None and "avaliar_viagem" not in j["acoes_permitidas"]


@pytest.mark.parametrize(
    ("codigo", "mensagem", "esperado"),
    [
        ("AG062", "", (404, "recurso_desligado")),
        ("AG063", "", (404, "nao_encontrado")),
        ("AG064", "", (409, "transicao_invalida")),
        ("AG065", "", (409, "avaliacao_prazo_encerrado")),
        ("23505", 'violates "avaliacoes_viagem_pkey"', (409, "viagem_ja_avaliada")),
    ],
)
def test_erros_do_banco(codigo: str, mensagem: str, esperado: tuple[int, str]) -> None:
    erro = traduzir_erro_banco(APIError({"code": codigo, "message": mensagem}))
    assert (erro.status, erro.codigo) == esperado


def test_repositorio_usa_a_rpc() -> None:
    cliente = MagicMock()
    repo = SupabaseRepositorio.__new__(SupabaseRepositorio)
    repo._c = cliente
    repo.avaliar_viagem("r", "u", 3, None)
    cliente.rpc.assert_called_once_with(
        "avaliar_viagem",
        {"p_requisicao_id": "r", "p_usuario_id": "u", "p_nota": 3, "p_comentario": None},
    )
    tabela = cliente.table.return_value
    consulta = tabela.select.return_value.eq.return_value.limit.return_value
    consulta.execute.return_value.data = []
    assert repo.obter_avaliacao("r") is None
    tabela.select.assert_called_once_with("nota,comentario,registrada_em")
