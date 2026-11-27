"""Motivo obrigatório ao negar e ao cancelar (coluna `requisicoes.motivo`).

Ordem das checagens: anti-IDOR (404), estado (409) e permissão (403) vêm ANTES do motivo (400).
O motivo é gravado no MESMO update da transição e devolvido na requisição (`motivo`: string|null).
No n8n (exceção LGPD aprovada em 2026-11-27) só sai em `cancelamento.motivo`
(`requisicao.cancelada`) e `negacao.motivo` (`requisicao.negada`), por allowlist; nenhum outro
evento tem bloco de motivo (saída/chegada seguem com a linha inteira). Nunca vai a log.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.errors import TransicaoInvalida
from app.notificacoes import EVENTOS
from app.notificacoes.n8n import BLOCOS_POR_EVENTO, montar_payload
from app.services.requisicoes import MAX_MOTIVO, ServicoRequisicoes
from tests.test_motorista import viagem_autorizada
from tests.test_notificacoes import (
    TOKEN,
    Gravador,
    Quebrado,
    esperar,
    montar_app,
    req_exemplo,
    webhook,
)
from tests.test_requisicoes import acao, corpo, criar

MOTIVO_SENSIVEL = "motivo-sensivel-que-nao-pode-vazar"
BLOCO_DO_EVENTO = {"requisicao.negada": "negacao", "requisicao.cancelada": "cancelamento"}


@pytest.fixture
def grav() -> Gravador:
    return Gravador()


@pytest.fixture
def client_n(repo, auth_admin, storage, grav):  # type: ignore[no-untyped-def]
    return montar_app(repo, grav, auth_admin, storage).test_client()


def post(client, auth, quem, rid, nome, **kwargs):  # type: ignore[no-untyped-def]
    return client.post(f"/api/requisicoes/{rid}/{nome}", headers=auth(quem.id), **kwargs)


def erro(r: Any) -> dict[str, Any]:
    return r.get_json()["erro"]


def quem_age(c: Any, nome: str) -> Any:
    return c.aut if nome == "negar" else c.sol


# ---------------------------------------------------------------- validação (400)
@pytest.mark.parametrize("nome", ["negar", "cancelar"])
@pytest.mark.parametrize(
    "kwargs",
    [
        {},  # sem corpo
        {"json": {}},  # motivo ausente
        {"json": {"motivo": None}},
        {"json": {"motivo": ""}},
        {"json": {"motivo": "   \n\t  "}},  # só espaços
        {"json": {"motivo": 123}},  # tipo errado
        {"json": {"motivo": ["x"]}},
        {"json": {"motivo": True}},
        {"json": ["motivo"]},  # corpo que não é objeto
        {"json": {"motivo": "x" * (MAX_MOTIVO + 1)}},  # longo demais
    ],
)
def test_motivo_invalido_da_400_e_nada_persiste(client, auth, repo, c, nome, kwargs):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    auditoria = list(repo.auditoria)
    r = post(client, auth, quem_age(c, nome), rid, nome, **kwargs)
    assert r.status_code == 400
    e = erro(r)
    assert e["codigo"] == "requisicao_invalida" and e["campo"] == "motivo"
    assert "motivo" in e["mensagem"] and nome in e["mensagem"]  # cita o motivo e a ação
    assert repo.requisicoes[rid]["status"] == "solicitada"
    assert repo.requisicoes[rid]["motivo"] is None
    assert repo.requisicoes[rid]["autorizado_por"] is None
    assert repo.requisicoes[rid]["cancelada_por"] is None
    assert repo.auditoria == auditoria


@pytest.mark.parametrize("nome", ["negar", "cancelar"])
def test_mensagens_claras_em_pt_br(client, auth, c, nome):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    quem = quem_age(c, nome)
    ausente = erro(post(client, auth, quem, rid, nome))["mensagem"]
    assert ausente == f"Informe o motivo para {nome} a requisição."
    tipo = erro(post(client, auth, quem, rid, nome, json={"motivo": 1}))["mensagem"]
    assert tipo == f"O motivo para {nome} a requisição deve ser texto."
    longo = erro(post(client, auth, quem, rid, nome, json={"motivo": "x" * 501}))["mensagem"]
    assert longo == f"O motivo para {nome} a requisição aceita no máximo 500 caracteres."


# ---------------------------------------------------------------- gravação e retorno
@pytest.mark.parametrize(("nome", "status"), [("negar", "negada"), ("cancelar", "cancelada")])
def test_motivo_gravado_aparado_e_devolvido(client, auth, repo, c, nome, status):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    bruto = "  Linha 1\r\nLinha 2  "
    r = post(client, auth, quem_age(c, nome), rid, nome, json={"motivo": bruto})
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["status"] == status and j["motivo"] == "Linha 1\nLinha 2"  # quebra preservada
    assert repo.requisicoes[rid]["motivo"] == "Linha 1\nLinha 2"
    # O dono e a equipe leem o motivo depois.
    for quem in (c.sol, c.aut):
        lido = client.get(f"/api/requisicoes/{rid}", headers=auth(quem.id)).get_json()
        assert lido["motivo"] == "Linha 1\nLinha 2"


@pytest.mark.parametrize("nome", ["negar", "cancelar"])
def test_motivo_no_limite_e_aceito(client, auth, repo, c, nome):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    motivo = "x" * MAX_MOTIVO
    r = post(client, auth, quem_age(c, nome), rid, nome, json={"motivo": f"  {motivo}  "})
    assert r.status_code == 200 and r.get_json()["motivo"] == motivo


def test_motivo_vai_no_mesmo_update_da_transicao(repo, c):  # type: ignore[no-untyped-def]
    svc = ServicoRequisicoes(repo)
    rid = svc.criar(c.sol, corpo(c.veiculo))["id"]
    chamadas: list[dict[str, Any]] = []
    original = repo.transicionar

    def espiao(requisicao_id: str, status_atual: str, campos: dict[str, Any]) -> Any:
        chamadas.append(dict(campos))
        return original(requisicao_id, status_atual, campos)

    repo.transicionar = espiao  # type: ignore[method-assign]
    svc.executar("negar", c.aut, rid, {"motivo": "Sem motorista."})
    assert chamadas == [
        {"status": "negada", "autorizado_por": c.aut.id, "motivo": "Sem motorista."}
    ]


def test_cancelar_autorizada_pela_equipe_exige_motivo(client, auth, repo, c):  # type: ignore[no-untyped-def]
    rid = viagem_autorizada(client, auth, repo, c)
    assert post(client, auth, c.aut, rid, "cancelar").status_code == 400
    assert repo.requisicoes[rid]["status"] == "autorizada"
    r = post(client, auth, c.aut, rid, "cancelar", json={"motivo": "Evento adiado."})
    assert r.status_code == 200 and r.get_json()["motivo"] == "Evento adiado."


def test_requisicao_nova_devolve_motivo_null(client, auth, c):  # type: ignore[no-untyped-def]
    j = criar(client, auth, c.sol, c.veiculo).get_json()
    assert "motivo" in j and j["motivo"] is None


# ---------------------------------------------------------------- outras ações ignoram motivo
def test_outras_acoes_ignoram_motivo(client, auth, repo, c):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    for nome in ("autorizar", "saida", "chegada"):
        r = post(client, auth, c.aut, rid, nome, json={"motivo": "não deve gravar"})
        assert r.status_code == 200, (nome, r.get_json())
        assert r.get_json()["motivo"] is None
    assert repo.requisicoes[rid]["motivo"] is None


def test_criacao_recusa_motivo_no_corpo(client, auth, c):  # type: ignore[no-untyped-def]
    r = criar(client, auth, c.sol, c.veiculo, motivo="x")  # allowlist da criação
    assert r.status_code == 400


# ---------------------------------------------------------------- precedência 404/409/403 > 400
def test_idor_404_antes_do_400(client, auth, repo, c):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    assert post(client, auth, c.outro, rid, "cancelar").status_code == 404
    assert post(client, auth, c.outro, rid, "cancelar", json={"motivo": ""}).status_code == 404
    assert repo.requisicoes[rid]["status"] == "solicitada"


def test_estado_409_antes_do_400(client, auth, repo, c):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    assert acao(client, auth, c.aut, rid, "negar").status_code == 200
    for nome in ("negar", "cancelar"):
        r = post(client, auth, c.aut, rid, nome)  # sem motivo, mas já negada
        assert r.status_code == 409 and erro(r)["codigo"] == "transicao_invalida"
    rid2 = viagem_autorizada(client, auth, repo, c, veiculo=repo.novo_veiculo())
    assert acao(client, auth, c.aut, rid2, "saida").status_code == 200
    r = post(client, auth, c.aut, rid2, "cancelar")  # em uso não cancela
    assert r.status_code == 409


def test_permissao_403_antes_do_400(client, auth, repo, c):  # type: ignore[no-untyped-def]
    # Solicitante não cancela a própria autorizada (regra do service, não da rota).
    rid = viagem_autorizada(client, auth, repo, c)
    r = post(client, auth, c.sol, rid, "cancelar")
    assert r.status_code == 403 and erro(r)["codigo"] == "sem_permissao"
    # Solicitante não nega (bloqueado na rota).
    rid2 = criar(client, auth, c.sol, repo.novo_veiculo()).get_json()["id"]
    assert post(client, auth, c.sol, rid2, "negar").status_code == 403
    # Autorizador não decide a própria requisição com a flag desligada.
    rid3 = criar(client, auth, c.aut, repo.novo_veiculo()).get_json()["id"]
    assert post(client, auth, c.aut, rid3, "negar").status_code == 403
    assert repo.requisicoes[rid]["status"] == "autorizada"
    assert repo.requisicoes[rid2]["status"] == repo.requisicoes[rid3]["status"] == "solicitada"


def test_vigilante_nao_cancela_a_propria_mesmo_sem_motivo(client, auth, repo, c):  # type: ignore[no-untyped-def]
    vig = repo.novo_perfil("vigilante")
    rid = criar(client, auth, vig, c.veiculo).get_json()["id"]
    assert post(client, auth, vig, rid, "cancelar").status_code == 403


# ---------------------------------------------------------------- visão por perfil
def test_vigilante_nao_ve_motivo_de_requisicao_alheia(client, auth, repo, c):  # type: ignore[no-untyped-def]
    vig = repo.novo_perfil("vigilante")
    rid = viagem_autorizada(client, auth, repo, c)
    repo.requisicoes[rid]["motivo"] = MOTIVO_SENSIVEL  # cenário defensivo
    j = client.get(f"/api/requisicoes/{rid}", headers=auth(vig.id)).get_json()
    assert "motivo" not in j and "observacao" not in j
    lista = client.get("/api/requisicoes", headers=auth(vig.id)).get_json()["itens"]
    assert MOTIVO_SENSIVEL not in json.dumps(lista)


def test_vigilante_ve_motivo_da_propria(client, auth, repo, c):  # type: ignore[no-untyped-def]
    vig = repo.novo_perfil("vigilante")
    rid = criar(client, auth, vig, c.veiculo).get_json()["id"]
    r = acao(client, auth, c.aut, rid, "cancelar", motivo="Pedido duplicado.")
    assert r.status_code == 200
    j = client.get(f"/api/requisicoes/{rid}", headers=auth(vig.id)).get_json()
    assert j["motivo"] == "Pedido duplicado."


# ---------------------------------------------------------------- concorrência
def test_cancelamentos_simultaneos_so_um_grava_o_motivo(repo, c):  # type: ignore[no-untyped-def]
    svc = ServicoRequisicoes(repo)
    rid = svc.criar(c.sol, corpo(c.veiculo))["id"]
    barreira = threading.Barrier(6)
    vencedores: list[str] = []
    perdedores: list[str] = []

    def tentar(i: int) -> None:
        barreira.wait()
        try:
            svc.executar("cancelar", c.aut, rid, {"motivo": f"motivo {i}"})
            vencedores.append(f"motivo {i}")
        except TransicaoInvalida:
            perdedores.append(f"motivo {i}")

    ts = [threading.Thread(target=tentar, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(vencedores) == 1 and len(perdedores) == 5
    assert repo.requisicoes[rid]["motivo"] == vencedores[0]
    assert [b for _, a, b in repo.auditoria if a == "solicitada"] == ["cancelada"]


# ---------------------------------------------------------------- webhook n8n (exceção 2026-11-27)
def _payload(grav: Gravador, i: int) -> dict[str, Any]:
    """Payload como o N8nWebhook montaria a partir do que o serviço entregou na chamada `i`."""
    evento, req = grav.chamadas[i]
    return montar_payload(
        evento,
        req,
        detalhes=grav.detalhes[i][1],
        contatos=grav.contatos[i],
        resumo=grav.resumos[i],
        blocos=grav.blocos[i],
    )


# 500 caracteres exatos, com quebra de linha, acentos e o marcador sensível no fim.
MOTIVO_LONGO = "Ação adiada.\n" + "x" * (MAX_MOTIVO - 13 - len(MOTIVO_SENSIVEL)) + MOTIVO_SENSIVEL


def test_motivo_longo_tem_o_tamanho_maximo() -> None:
    assert len(MOTIVO_LONGO) == MAX_MOTIVO and "\n" in MOTIVO_LONGO


@pytest.mark.parametrize(("nome", "evento"), [("negar", "negada"), ("cancelar", "cancelada")])
def test_webhook_leva_o_motivo_inteiro(client_n, auth, repo, c, grav, nome, evento):  # type: ignore[no-untyped-def]
    rid = criar(client_n, auth, c.sol, c.veiculo).get_json()["id"]
    r = acao(client_n, auth, quem_age(c, nome), rid, nome, motivo=MOTIVO_LONGO)
    assert r.status_code == 200 and r.get_json()["motivo"] == MOTIVO_LONGO
    assert grav.eventos[-1] == f"requisicao.{evento}"
    i = len(grav.chamadas) - 1
    p = _payload(grav, i)
    bloco = BLOCO_DO_EVENTO[f"requisicao.{evento}"]
    assert p[bloco]["motivo"] == MOTIVO_LONGO  # sem corte, quebra de linha preservada
    assert "motivo" not in p  # nunca no topo do payload
    assert grav.detalhes[i][1] is None  # negada/cancelada não levam a linha inteira
    # Só no bloco do evento: contatos e resumo não mudam; o texto aparece uma única vez.
    for extra in (grav.contatos[i], grav.resumos[i]):
        assert MOTIVO_SENSIVEL not in json.dumps(extra, ensure_ascii=False, default=str)
    texto = json.dumps(p, ensure_ascii=False, default=str)
    assert texto.count(MOTIVO_SENSIVEL) == 1
    # Notificações internas (e o push, que sai delas) não levam o motivo. No banco quem as cria
    # são regras SQL (fora do backend); aqui a guarda cobre o caminho do Flask.
    assert MOTIVO_SENSIVEL not in json.dumps(repo.notificacoes, ensure_ascii=False, default=str)


def test_negada_leva_so_o_motivo_e_cancelada_mantem_origem(client_n, auth, c, grav):  # type: ignore[no-untyped-def]
    r1 = criar(client_n, auth, c.sol, c.veiculo).get_json()["id"]
    acao(client_n, auth, c.aut, r1, "negar", motivo="Sem veículo.")
    assert grav.blocos[-1] == {"negacao": {"motivo": "Sem veículo."}}
    r2 = criar(client_n, auth, c.sol, c.veiculo).get_json()["id"]
    acao(client_n, auth, c.sol, r2, "cancelar", motivo="Viagem adiada.")
    assert grav.blocos[-1] == {
        "cancelamento": {
            "origem": "solicitante",
            "status_anterior": "solicitada",
            "motivo": "Viagem adiada.",
        }
    }


def test_so_negada_e_cancelada_levam_bloco_de_motivo(client_n, auth, repo, c, grav):  # type: ignore[no-untyped-def]
    # Allowlist: só esses dois eventos declaram o campo `motivo`.
    com_motivo = {
        e for e, bl in BLOCOS_POR_EVENTO.items() if any("motivo" in x for x in bl.values())
    }
    assert com_motivo == set(BLOCO_DO_EVENTO)
    # Fluxo real com todos os eventos de requisição; o motivo sensível fica gravado numa
    # requisição negada e noutra cancelada, e não pode aparecer nos demais eventos.
    rid = viagem_autorizada(client_n, auth, repo, c)
    assert acao(client_n, auth, c.aut, rid, "saida").status_code == 200
    assert acao(client_n, auth, c.aut, rid, "chegada").status_code == 200
    v2, v3 = repo.novo_veiculo(), repo.novo_veiculo()
    r2 = criar(client_n, auth, c.sol, v2).get_json()["id"]
    acao(client_n, auth, c.aut, r2, "negar", motivo=MOTIVO_SENSIVEL)
    r3 = criar(client_n, auth, c.sol, v3).get_json()["id"]
    acao(client_n, auth, c.sol, r3, "cancelar", motivo=MOTIVO_SENSIVEL)
    vistos: set[str] = set()
    for i, (evento, _) in enumerate(grav.chamadas):
        vistos.add(evento)
        p = _payload(grav, i)
        if evento in BLOCO_DO_EVENTO:
            assert p[BLOCO_DO_EVENTO[evento]]["motivo"] == MOTIVO_SENSIVEL
            outro = ({"negacao", "cancelamento"} - {BLOCO_DO_EVENTO[evento]}).pop()
            assert outro not in p
            continue
        assert not {"negacao", "cancelamento"} & set(p), evento
        assert MOTIVO_SENSIVEL not in json.dumps(p, ensure_ascii=False, default=str), evento
    assert {"requisicao.saida", "requisicao.chegada", *BLOCO_DO_EVENTO} <= vistos


def test_allowlist_dos_blocos_de_motivo() -> None:
    blocos: dict[str, dict[str, Any]] = {
        "negacao": {"motivo": "m1", "autorizado_por": "pessoa-2", "observacao": "obs"},
        "cancelamento": {"origem": "equipe", "status_anterior": "autorizada", "motivo": "m2"},
        "intruso": {"motivo": "m3"},
    }
    p = montar_payload("requisicao.negada", req_exemplo(), blocos=blocos)
    assert p["negacao"] == {"motivo": "m1"}  # chave extra não passa
    assert "cancelamento" not in p and "intruso" not in p and "motivo" not in p
    assert p["versao"] == 1
    p = montar_payload("requisicao.cancelada", req_exemplo(), blocos=blocos)
    assert p["cancelamento"]["motivo"] == "m2" and "negacao" not in p and "intruso" not in p
    for evento in EVENTOS - set(BLOCO_DO_EVENTO):
        texto = json.dumps(montar_payload(evento, req_exemplo(), blocos=blocos))
        assert '"negacao"' not in texto and "m1" not in texto and "m2" not in texto, evento
    # Bloco vazio: o campo da allowlist sai null; bloco ausente ou inválido: omitido.
    vazio = montar_payload("requisicao.negada", req_exemplo(), blocos={"negacao": {}})
    assert vazio["negacao"] == {"motivo": None}
    assert "negacao" not in montar_payload("requisicao.negada", req_exemplo())
    lixo = {"negacao": "texto"}
    assert "negacao" not in montar_payload("requisicao.negada", req_exemplo(), blocos=lixo)  # type: ignore[arg-type]


@pytest.mark.parametrize(("nome", "bloco"), [("negar", "negacao"), ("cancelar", "cancelamento")])
def test_motivo_vem_da_linha_gravada_e_nulo_sai_null(repo, c, nome, bloco):  # type: ignore[no-untyped-def]
    grav = Gravador()
    svc = ServicoRequisicoes(repo, notificador=grav)
    rid = svc.criar(c.sol, corpo(c.veiculo))["id"]
    original = repo.transicionar

    def sem_motivo(requisicao_id: str, status_atual: str, campos: dict[str, Any]) -> Any:
        linha = original(requisicao_id, status_atual, campos)
        return {**linha, "motivo": None}  # o que o banco devolveu é o que vale

    repo.transicionar = sem_motivo  # type: ignore[method-assign]
    svc.executar(nome, quem_age(c, nome), rid, {"motivo": MOTIVO_SENSIVEL})
    assert grav.blocos[-1][bloco]["motivo"] is None  # type: ignore[index]
    assert _payload(grav, len(grav.chamadas) - 1)[bloco]["motivo"] is None


def test_corpo_http_leva_o_motivo_inteiro_e_continua_assinado() -> None:
    recebidos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        recebidos.append(req)
        return httpx.Response(200)

    n = webhook(h)
    n.notificar("requisicao.negada", req_exemplo(), blocos={"negacao": {"motivo": MOTIVO_LONGO}})
    assert esperar(lambda: len(recebidos) == 1)
    n.fechar()
    r = recebidos[0]
    assert json.loads(r.content)["negacao"] == {"motivo": MOTIVO_LONGO}
    ts = r.headers["X-Timestamp"]
    mac = hmac.new(TOKEN.encode(), ts.encode() + b"." + r.content, hashlib.sha256)
    assert r.headers["X-Assinatura"] == "sha256=" + mac.hexdigest()
    assert r.headers["Authorization"] == f"Bearer {TOKEN}"
    for cab in ("X-Timestamp", "X-Entrega-Id", "X-Evento-Id"):  # cabeçalhos inalterados
        assert r.headers.get(cab)


@pytest.mark.parametrize("falha", ["http", "excecao"])
def test_entrega_com_falha_nao_loga_o_corpo(caplog, falha) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)

    def h(req: httpx.Request) -> httpx.Response:
        if falha == "excecao":  # mensagem da exceção com o corpo: só o tipo pode ir a log
            raise httpx.ConnectError(req.content.decode())
        return httpx.Response(500, text=req.content.decode())

    n = webhook(h)
    n.notificar(
        "requisicao.cancelada", req_exemplo(), blocos={"cancelamento": {"motivo": MOTIVO_LONGO}}
    )
    assert esperar(lambda: n.falhas == 1)
    n.fechar()
    assert "entrega desistida evento=requisicao.cancelada" in caplog.text
    assert MOTIVO_SENSIVEL not in caplog.text and "Ação adiada" not in caplog.text


def test_saida_e_chegada_levam_a_coluna_motivo_na_linha(client_n, auth, c, grav):  # type: ignore[no-untyped-def]
    # Regra permanente do CLAUDE.md: coluna nova em `requisicoes` chega em saída e chegada.
    rid = criar(client_n, auth, c.sol, c.veiculo).get_json()["id"]
    for nome in ("autorizar", "saida", "chegada"):
        assert acao(client_n, auth, c.aut, rid, nome).status_code == 200
    por_evento = dict(grav.detalhes)
    for evento in ("requisicao.saida", "requisicao.chegada"):
        linha = por_evento[evento]["requisicao"]
        assert "motivo" in linha and linha["motivo"] is None


@pytest.mark.parametrize("nome", ["negar", "cancelar"])
def test_motivo_nunca_vai_a_log(client_n, auth, c, caplog, nome):  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    rid = criar(client_n, auth, c.sol, c.veiculo).get_json()["id"]
    quem = quem_age(c, nome)
    post(client_n, auth, quem, rid, nome, json={"motivo": "x" * 600 + MOTIVO_SENSIVEL})  # 400
    post(client_n, auth, quem, rid, nome, json={"motivo": MOTIVO_SENSIVEL})  # 200
    assert MOTIVO_SENSIVEL not in caplog.text


def test_motivo_nao_vaza_com_notificador_quebrado(repo, auth_admin, storage, auth, c, caplog):  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    cli = montar_app(repo, Quebrado(), auth_admin, storage).test_client()
    rid = criar(cli, auth, c.sol, c.veiculo).get_json()["id"]
    r = acao(cli, auth, c.aut, rid, "negar", motivo=MOTIVO_SENSIVEL)
    assert r.status_code == 200 and r.get_json()["motivo"] == MOTIVO_SENSIVEL
    assert MOTIVO_SENSIVEL not in caplog.text


def test_admin_dados_aceita_motivo_na_importacao() -> None:
    from app.services.admin_dados import ESQUEMA

    assert ESQUEMA["requisicoes"]["motivo"] == (("texto", 500), False)


def test_colunas_req_inclui_motivo() -> None:
    from app.repositorios.supabase_repo import COLUNAS_REQ_SET

    assert "motivo" in COLUNAS_REQ_SET


def test_config_irrelevante_para_motivo(client, auth, repo, c):  # type: ignore[no-untyped-def]
    # Com recursos opcionais ligados, a regra do motivo é a mesma.
    repo.config = replace(repo.ler_configuracoes(), motorista=True, quilometragem=True)
    rid = criar(client, auth, c.sol, c.veiculo).get_json()["id"]
    assert post(client, auth, c.aut, rid, "negar").status_code == 400
    assert acao(client, auth, c.aut, rid, "negar").status_code == 200
