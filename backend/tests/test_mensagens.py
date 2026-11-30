"""Mensagens da requisição: flag, participantes, IDOR, estado, ocultação, validação, rate limit,
sigilo do texto (logs, auditoria, webhook, avisos) e repositório (sem rede)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest
from postgrest.exceptions import APIError

from app.errors import ErroApi
from app.notificacoes.push import TIPOS_PUSH, montar_payload
from app.repositorios.supabase_repo import SupabaseRepositorio, traduzir_erro_banco
from app.services.notificacoes import TIPOS_SO_SINO, apresentar
from tests.test_motorista import atribuir, viagem_autorizada
from tests.test_notificacoes import Gravador, montar_app
from tests.test_requisicoes import acao, criar

SEGREDO = "texto-da-mensagem-que-nao-pode-vazar"
CHAVES = {"id", "autor", "minha", "texto", "oculta", "enviada_em", "acoes_permitidas"}


@pytest.fixture(autouse=True)
def _ligada(repo):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, comunicacao_requisicao=True, motorista=True)


@pytest.fixture
def mot(repo):  # type: ignore[no-untyped-def]
    return repo.novo_perfil("motorista")


def _criar(client, auth, c) -> str:  # type: ignore[no-untyped-def]
    return criar(client, auth, c.sol, c.veiculo).get_json()["id"]


def _enviar(client, auth, quem, rid, corpo: Any = None):  # type: ignore[no-untyped-def]
    corpo = {"texto": SEGREDO} if corpo is None else corpo
    return client.post(f"/api/requisicoes/{rid}/mensagens", json=corpo, headers=auth(quem.id))


def _listar(client, auth, quem, rid):  # type: ignore[no-untyped-def]
    return client.get(f"/api/requisicoes/{rid}/mensagens", headers=auth(quem.id))


def _ocultar(client, auth, quem, mid):  # type: ignore[no-untyped-def]
    return client.post(f"/api/mensagens/{mid}/ocultar", headers=auth(quem.id))


def _detalhe(client, auth, quem, rid) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(quem.id))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _erro(r: Any) -> tuple[int, str]:
    return r.status_code, r.get_json()["erro"]["codigo"]


def test_envio_e_leitura(client, auth, c) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    r = _enviar(client, auth, c.sol, rid)
    assert r.status_code == 201, r.get_json()
    assert r.headers["Cache-Control"] == "no-store"
    j = r.get_json()
    assert set(j) == {"mensagens", "acoes_permitidas"} and j["acoes_permitidas"] == ["enviar"]
    m = j["mensagens"][0]
    assert set(m) == CHAVES
    assert m["autor"] == {"papel": "Solicitante", "nome": c.sol.nome}
    assert (m["minha"], m["texto"], m["oculta"], m["acoes_permitidas"]) == (
        True,
        SEGREDO,
        False,
        [],
    )
    lida = _listar(client, auth, c.sol, rid)
    assert lida.headers["Cache-Control"] == "no-store" and lida.get_json() == j


def test_nomes_conforme_quem_le(client, auth, repo, c, mot) -> None:  # type: ignore[no-untyped-def]
    rid = viagem_autorizada(client, auth, repo, c, mot)
    for quem in (c.sol, c.aut, mot, c.adm):
        assert _enviar(client, auth, quem, rid).status_code == 201
    equipe = {"papel": "Equipe"}
    esperado = {
        c.sol.id: [
            {"papel": "Solicitante", "nome": c.sol.nome},
            equipe,
            {"papel": "Motorista"},
            equipe,
        ],
        mot.id: [
            {"papel": "Solicitante"},
            equipe,
            {"papel": "Motorista", "nome": mot.nome},
            equipe,
        ],
        c.aut.id: [
            {"papel": "Solicitante", "nome": c.sol.nome},
            {"papel": "Equipe", "nome": c.aut.nome},
            {"papel": "Motorista", "nome": mot.nome},
            {"papel": "Equipe", "nome": c.adm.nome},
        ],
    }
    for quem in (c.sol, mot, c.aut):
        r = _listar(client, auth, quem, rid)
        itens = r.get_json()["mensagens"]
        assert [m["autor"] for m in itens] == esperado[quem.id]
        assert [m["minha"] for m in itens].count(True) == 1
        bruto = r.get_data(as_text=True)
        assert "autor_id" not in bruto and "@" not in bruto and "telefone" not in bruto
        assert not any(p.id in bruto for p in (c.sol, c.aut, c.adm, mot))
        # o banco recorta por usuário: o id vem sempre do JWT
        assert repo.chamadas_listar_mensagens[-1] == (rid, quem.id)


def test_motorista_substituido_perde_acesso(client, auth, repo, c, mot) -> None:  # type: ignore[no-untyped-def]
    rid = viagem_autorizada(client, auth, repo, c, mot)
    _enviar(client, auth, mot, rid)
    novo = repo.novo_perfil("motorista")
    assert atribuir(client, auth, c.aut, rid, novo.id).status_code == 200
    assert _listar(client, auth, mot, rid).status_code == 404
    assert _enviar(client, auth, mot, rid).status_code == 404
    assert _listar(client, auth, novo, rid).status_code == 200
    # a mensagem do motorista anterior segue identificada como de motorista, sem nome
    assert _listar(client, auth, c.sol, rid).get_json()["mensagens"][0]["autor"] == {
        "papel": "Motorista"
    }


def test_motorista_so_com_a_flag_dele(client, auth, repo, c, mot) -> None:  # type: ignore[no-untyped-def]
    rid = viagem_autorizada(client, auth, repo, c, mot)
    repo.config = replace(repo.config, motorista=False)
    assert _erro(_listar(client, auth, mot, rid)) == (404, "recurso_desligado")
    assert _erro(_enviar(client, auth, mot, rid)) == (404, "recurso_desligado")
    assert not repo.mensagens


@pytest.mark.parametrize("quem", ["outro", "motorista", "vigilante", "vigilante_dono"])
def test_nao_participante_404(client, auth, repo, c, quem) -> None:  # type: ignore[no-untyped-def]
    perfil = c.outro if quem == "outro" else repo.novo_perfil(quem.split("_")[0])
    designado = repo.novo_perfil("motorista")  # o motorista testado nunca é o da viagem
    rid = viagem_autorizada(client, auth, repo, c, designado)
    if quem == "vigilante_dono":
        repo.requisicoes[rid]["usuario_id"] = perfil.id
    for r in (_listar(client, auth, perfil, rid), _enviar(client, auth, perfil, rid)):
        assert r.status_code == 404, r.get_json()
    assert not repo.mensagens and not repo.chamadas_listar_mensagens
    r = client.get(f"/api/requisicoes/{rid}", headers=auth(perfil.id))
    assert "ver_mensagens" not in (r.get_json().get("acoes_permitidas") or [])


def test_sem_token_e_id_invalido(client, auth, c) -> None:  # type: ignore[no-untyped-def]
    rid = str(uuid.uuid4())
    assert client.get(f"/api/requisicoes/{rid}/mensagens").status_code == 401
    assert client.post(f"/api/requisicoes/{rid}/mensagens", json={}).status_code == 401
    assert client.post(f"/api/mensagens/{rid}/ocultar").status_code == 401
    assert _listar(client, auth, c.sol, rid).status_code == 404
    assert _listar(client, auth, c.sol, "abc").status_code in (400, 404)
    assert _ocultar(client, auth, c.adm, "abc").status_code in (400, 404)


def test_acao_so_no_detalhe(client, auth, repo, c, mot) -> None:  # type: ignore[no-untyped-def]
    rid = viagem_autorizada(client, auth, repo, c, mot)
    for quem in (c.sol, c.aut, c.adm, mot):
        j = _detalhe(client, auth, quem, rid)
        assert "ver_mensagens" in j["grupos_acao"]["consultar"]
        item = client.get("/api/requisicoes", headers=auth(quem.id)).get_json()["itens"][0]
        assert "ver_mensagens" not in item["acoes_permitidas"]


@pytest.mark.parametrize("final", ["negar", "cancelar", "concluir"])
def test_encerrada_so_leitura(client, auth, repo, c, final) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    _enviar(client, auth, c.sol, rid)
    passos = ["autorizar", "saida", "chegada"] if final == "concluir" else [final]
    for passo in passos:
        assert acao(client, auth, c.aut, rid, passo).status_code == 200
    assert _erro(_enviar(client, auth, c.sol, rid)) == (409, "requisicao_encerrada")
    assert len(repo.mensagens) == 1
    j = _listar(client, auth, c.sol, rid).get_json()
    assert j["acoes_permitidas"] == [] and j["mensagens"][0]["texto"] == SEGREDO
    assert "ver_mensagens" in _detalhe(client, auth, c.sol, rid)["acoes_permitidas"]
    # ocultar segue permitido na requisição encerrada
    assert _ocultar(client, auth, c.adm, repo.mensagens[0]["id"]).status_code == 200


@pytest.mark.parametrize("passos", [[], ["autorizar"], ["autorizar", "saida"]])
def test_abertas_aceitam_envio(client, auth, c, passos) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    for passo in passos:
        assert acao(client, auth, c.aut, rid, passo).status_code == 200
    assert _enviar(client, auth, c.sol, rid).status_code == 201


def test_admin_oculta_para_todos(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    _enviar(client, auth, c.sol, rid)
    mid = _listar(client, auth, c.adm, rid).get_json()["mensagens"][0]["id"]
    assert _listar(client, auth, c.adm, rid).get_json()["mensagens"][0]["acoes_permitidas"] == [
        "ocultar"
    ]
    for quem in (c.sol, c.aut, c.outro):
        assert _ocultar(client, auth, quem, mid).status_code == 403
    r = _ocultar(client, auth, c.adm, mid)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    for quem in (c.sol, c.aut, c.adm):
        resposta = _listar(client, auth, quem, rid)
        m = resposta.get_json()["mensagens"][0]
        assert (m["oculta"], m["texto"], m["acoes_permitidas"]) == (True, None, [])
        assert SEGREDO not in resposta.get_data(as_text=True)
    assert _erro(_ocultar(client, auth, c.adm, mid)) == (409, "mensagem_ja_ocultada")
    r = _ocultar(client, auth, c.adm, str(uuid.uuid4()))
    assert r.status_code == 404
    assert r.get_json()["erro"]["mensagem"] == "Mensagem não encontrada."


def test_texto_oculto_nunca_sai_mesmo_se_o_banco_mandar(client, auth, repo, c, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    linha = {
        "id": str(uuid.uuid4()),
        "autor_id": c.sol.id,
        "texto": SEGREDO,
        "oculta": True,
        "enviada_em": "2026-11-29T12:00:00+00:00",
    }
    monkeypatch.setattr(repo, "listar_mensagens", lambda _r, _u: [linha])
    assert SEGREDO not in _listar(client, auth, c.adm, rid).get_data(as_text=True)


def test_desligada_recusa_sem_apagar(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    _enviar(client, auth, c.sol, rid)
    mid = repo.mensagens[0]["id"]
    repo.config = replace(repo.config, comunicacao_requisicao=False)
    for r in (
        _listar(client, auth, c.sol, rid),
        _enviar(client, auth, c.sol, rid),
        _ocultar(client, auth, c.adm, mid),
    ):
        assert _erro(r) == (404, "recurso_desligado")
    assert "ver_mensagens" not in _detalhe(client, auth, c.sol, rid)["acoes_permitidas"]
    assert len(repo.mensagens) == 1 and repo.mensagens[0]["oculta"] is False


@pytest.mark.parametrize(
    "corpo",
    [
        {},
        {"texto": ""},
        {"texto": "  \n  "},
        {"texto": "\x00​"},
        {"texto": "\u2028\u2029"},
        {"texto": "a" * 501},
        {"texto": 5},
        {"texto": None},
        {"texto": "oi", "autor_id": "x"},
        ["oi"],
    ],
    ids=[
        "vazio",
        "branco",
        "espacos",
        "controle",
        "separadores",
        "longo",
        "numero",
        "nulo",
        "extra",
        "lista",
    ],
)
def test_corpo_invalido(client, auth, repo, c, corpo) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    r = _enviar(client, auth, c.sol, rid, corpo)
    assert r.status_code == 400, r.get_json()
    assert "aaaa" not in r.get_data(as_text=True) and not repo.mensagens


@pytest.mark.parametrize(
    ("enviado", "gravado"),
    [
        ("  bom\r\ndia\x00​  ", "bom\ndia"),
        ("\u2028bom\u2028dia\u2029tarde\u2029", "bom\ndia\ntarde"),
        ("a" * 500, "a" * 500),
    ],
    ids=["limpeza", "separadores_unicode", "limite"],
)
def test_texto_limpo(client, auth, repo, c, enviado, gravado) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    assert _enviar(client, auth, c.sol, rid, {"texto": enviado}).status_code == 201
    assert repo.mensagens[0]["texto"] == gravado


def test_rate_limit_por_usuario(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    rid = _criar(client, auth, c)
    codigos = [_enviar(client, auth, c.sol, rid).status_code for _ in range(11)]
    assert codigos == [201] * 10 + [429]
    assert _enviar(client, auth, c.aut, rid).status_code == 201  # cota própria
    assert _listar(client, auth, c.sol, rid).status_code == 200


def test_texto_fora_de_logs_auditoria_e_webhook(  # type: ignore[no-untyped-def]
    repo, auth, auth_admin, storage, c, caplog
):
    caplog.set_level(logging.DEBUG)
    grav = Gravador()
    client = montar_app(repo, grav, auth_admin, storage).test_client()
    rid = _criar(client, auth, c)
    antes = len(grav.chamadas)
    _enviar(client, auth, c.sol, rid)
    _ocultar(client, auth, c.adm, repo.mensagens[0]["id"])
    _enviar(client, auth, c.sol, rid)
    assert len(grav.chamadas) == antes  # mensagem não gera webhook
    for passo in ("autorizar", "saida", "chegada"):
        assert acao(client, auth, c.aut, rid, passo).status_code == 200
    enviado = str((grav.chamadas, grav.detalhes, grav.contatos, grav.resumos, grav.blocos))
    assert "requisicao.chegada" in enviado and SEGREDO not in enviado
    assert SEGREDO not in str(repo.eventos) and SEGREDO not in str(repo.auditoria)
    assert SEGREDO not in caplog.text


@pytest.mark.parametrize(
    ("tipo", "titulo", "destino"),
    [
        ("mensagem_requisicao", "Nova mensagem", "/requisicoes/detalhe?id="),
        ("mensagem_motorista", "Nova mensagem na viagem", "/motorista/detalhe?id="),
    ],
)
def test_avisos_genericos(tipo: str, titulo: str, destino: str) -> None:
    rid = str(uuid.uuid4())
    item = {"id": str(uuid.uuid4()), "tipo": tipo, "requisicao_id": rid, "codigo": SEGREDO}
    sino = apresentar(item)
    push = montar_payload(item)
    for aviso in (sino, push):
        assert aviso["titulo"] == titulo
        assert aviso["destino"] == f"{destino}{rid}" and SEGREDO not in str(aviso)
    assert tipo in TIPOS_PUSH and tipo in TIPOS_SO_SINO


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("AG066", (404, "recurso_desligado")),
        ("AG067", (404, "nao_encontrado")),
        ("AG068", (409, "requisicao_encerrada")),
        ("AG069", (409, "mensagem_ja_ocultada")),
        ("AG002", (403, "sem_permissao")),
    ],
)
def test_erros_do_banco(codigo: str, esperado: tuple[int, str]) -> None:
    erro = traduzir_erro_banco(APIError({"code": codigo, "message": SEGREDO}))
    assert (erro.status, erro.codigo) == esperado and SEGREDO not in erro.mensagem


def test_marcador_proprio_de_atualizacao(client, auth, repo, c) -> None:  # type: ignore[no-untyped-def]
    def ler(quem: Any) -> dict[str, str]:
        return client.get("/api/atualizacoes", headers=auth(quem.id)).get_json()["recursos"]

    rid = _criar(client, auth, c)
    antes = ler(c.sol)
    _enviar(client, auth, c.sol, rid)
    depois = ler(c.sol)
    assert antes["mensagens"] != depois["mensagens"]
    assert antes["requisicoes"] == depois["requisicoes"]
    _ocultar(client, auth, c.adm, repo.mensagens[0]["id"])
    assert ler(c.sol)["mensagens"] != depois["mensagens"]
    assert SEGREDO not in str(depois)


@pytest.mark.parametrize("extra", [{}, {"mensagens": "7"}], ids=["banco_antigo", "novo"])
def test_repositorio_repassa_o_marcador(extra: dict[str, str]) -> None:
    repo, cliente = _repo_mock()
    base = {k: "0" for k in ("requisicoes", "notificacoes", "veiculos", "configuracoes")}
    dados = {**base, "usuarios": None, "nao_lidas": 0, **extra}
    cliente.rpc.return_value.execute.return_value.data = dados
    assert repo.versoes_atualizacao("u") == {"mensagens": "0", **dados}


@pytest.mark.parametrize("valor", [None, 7])
def test_repositorio_recusa_marcador_invalido(valor: Any) -> None:
    repo, cliente = _repo_mock()
    base = {k: "0" for k in ("requisicoes", "notificacoes", "veiculos", "configuracoes")}
    cliente.rpc.return_value.execute.return_value.data = {
        **base,
        "usuarios": None,
        "nao_lidas": 0,
        "mensagens": valor,
    }
    with pytest.raises(ErroApi):
        repo.versoes_atualizacao("u")


def _repo_mock() -> tuple[SupabaseRepositorio, MagicMock]:
    cliente = MagicMock()
    repo = SupabaseRepositorio.__new__(SupabaseRepositorio)
    repo._c = cliente
    return repo, cliente


def test_repositorio_usa_as_rpcs() -> None:
    repo, cliente = _repo_mock()
    repo.enviar_mensagem("r", "u", "oi")
    cliente.rpc.assert_called_with(
        "enviar_mensagem", {"p_requisicao_id": "r", "p_autor_id": "u", "p_texto": "oi"}
    )
    cliente.rpc.return_value.execute.return_value.data = [
        {"id": "m", "autor_id": "u", "texto": None, "oculta": True, "enviada_em": "t", "x": 1}
    ]
    assert repo.listar_mensagens("r", "u") == [
        {"id": "m", "autor_id": "u", "texto": None, "oculta": True, "enviada_em": "t"}
    ]
    cliente.rpc.assert_called_with(
        "listar_mensagens", {"p_requisicao_id": "r", "p_usuario_id": "u"}
    )
    for dados in ({"requisicao_id": "r"}, [{"requisicao_id": "r"}]):
        cliente.rpc.return_value.execute.return_value.data = dados
        assert repo.ocultar_mensagem("m", "a") == "r"
    cliente.rpc.assert_called_with("ocultar_mensagem", {"p_mensagem_id": "m", "p_admin_id": "a"})
    cliente.rpc.return_value.execute.return_value.data = None
    with pytest.raises(ErroApi):
        repo.ocultar_mensagem("m", "a")


def test_texto_recusado_pelo_banco_nao_vaza(caplog) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    repo, cliente = _repo_mock()
    cliente.rpc.return_value.execute.side_effect = APIError(
        {"code": "23514", "message": SEGREDO, "details": f"Failing row contains ({SEGREDO})"}
    )
    with pytest.raises(ErroApi) as capturado:
        repo.enviar_mensagem("r", "u", SEGREDO)
    erro = capturado.value
    assert (erro.status, erro.codigo, erro.campo) == (400, "mensagem_invalida", "texto")
    assert SEGREDO not in erro.mensagem and SEGREDO not in caplog.text
    assert erro.__suppress_context__
