"""Migrations 20261214120000..120300: recurso comunicacao_requisicao (mensagens na requisicao).

Cobre: flag (AG066, admin, auditoria, fora da exportacao); participantes e IDOR (AG067); motorista designado,
troca e corte por designacao; vigilante e inativo fora; requisicao encerrada (AG068); texto (23514); lista
(ordem, 200); ocultacao (AG002/AG067/AG069, sem texto); concorrencia; notificacoes (tipos, autor, uma nao
lida); expurgo de 12 meses; grants; marcador de atualizacao; idempotencia.

Somente banco local/dev DESCARTAVEL (ver dbhelpers.py).

    pytest supabase/tests/test_comunicacao_requisicao.py -m db_local -p no:xdist
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

_MIG = Path(__file__).resolve().parents[1] / "migrations"
MIGRATIONS = [
    (_MIG / n).read_text(encoding="utf-8")
    for n in (
        "20261214120000_comunicacao_requisicao_flag.sql",
        "20261214120100_comunicacao_mensagens.sql",
        "20261214120200_comunicacao_notificacoes.sql",
        "20261214120300_comunicacao_retencao_atualizacoes.sql",
        "20261214120400_atualizacoes_versao_revisao.sql",
    )
]
ENVIAR = "select public.enviar_mensagem(%s, %s, %s)"
LISTAR = "select public.listar_mensagens(%s, %s)"
OCULTAR = "select public.ocultar_mensagem(%s, %s)"
EXPURGO = "select public.expurgar_mensagens()"
MARCADOR = "select set_config('sisveiculos.expurgo_mensagens', '1', true)"
TABELAS = ("public.mensagens_requisicao", "public.mensagens_ocultacoes")


# --- apoio -----------------------------------------------------------------------------------------------
def _um(sql: str, params: tuple = ()) -> object:
    with h.conectar() as c:
        linha = c.execute(sql, params).fetchone()  # type: ignore[arg-type]
    assert linha is not None
    return linha[0]


def _flag(nome: str, valor: bool, por: uuid.UUID | None) -> None:
    with h.conectar() as c:
        c.execute(
            f"update public.configuracoes set {nome} = %s, alterado_por = %s where id",  # type: ignore[arg-type]
            (valor, por),
        )


def _rpc(sql: str, params: tuple) -> object:
    """Chama a RPC como o backend (service_role), gravando de verdade."""
    with h.conectar() as c:
        c.execute("set role service_role")
        linha = c.execute(sql, params).fetchone()  # type: ignore[arg-type]
    assert linha is not None
    return linha[0]


def _codigo(sql: str, params: tuple) -> str | None:
    with pytest.raises(psycopg.Error) as exc:
        _rpc(sql, params)
    return h.sqlstate(exc)


def enviar(rid: uuid.UUID, uid: uuid.UUID, texto: str = "oi") -> dict:
    ret = _rpc(ENVIAR, (rid, uid, texto))
    assert isinstance(ret, dict)
    return ret


def listar(rid: uuid.UUID, uid: uuid.UUID) -> list[dict]:
    ret = _rpc(LISTAR, (rid, uid))
    assert isinstance(ret, list)
    return ret


def textos(rid: uuid.UUID, uid: uuid.UUID) -> list[str | None]:
    return [m["texto"] for m in listar(rid, uid)]


def designar(rid: uuid.UUID, motorista: uuid.UUID | None, por: uuid.UUID) -> None:
    with h.conectar() as c:
        c.execute(
            "update public.requisicoes set motorista_id = %s, motorista_alterado_por = %s where id = %s",
            (motorista, por, rid),
        )


@dataclass
class Cena:
    admin: uuid.UUID
    aut: uuid.UUID
    dono: uuid.UUID
    mot: uuid.UUID
    mot2: uuid.UUID
    rid: uuid.UUID


@pytest.fixture
def admin() -> uuid.UUID:
    return h.admin_ativo_qualquer() or h.criar_usuario("tmsg-admin", "admin")


@pytest.fixture(autouse=True)
def _flags_ligadas(admin: uuid.UUID) -> Iterator[None]:
    antes = {n: bool(_um(f"select {n} from public.configuracoes")) for n in ("motorista", "comunicacao_requisicao")}
    for nome in antes:
        _flag(nome, True, admin)
    try:
        yield
    finally:
        for nome, valor in antes.items():
            _flag(nome, valor, admin)


def _solicitada(dono: uuid.UUID, admin: uuid.UUID) -> uuid.UUID:
    veiculo = h.veiculo_livre(admin)
    with h.conectar() as c:
        return h.inserir_requisicao(c, dono, veiculo)


@pytest.fixture
def cena(admin: uuid.UUID) -> Iterator[Cena]:
    """Requisicao 'solicitada' do dono; autorizador e dois motoristas ainda sem designacao."""
    dono = h.criar_usuario("tmsg-dono")
    nova = Cena(
        admin=admin,
        aut=h.criar_usuario("tmsg-aut", "autorizador"),
        dono=dono,
        mot=h.criar_usuario("tmsg-mot", "motorista"),
        mot2=h.criar_usuario("tmsg-mot2", "motorista"),
        rid=_solicitada(dono, admin),
    )
    yield nova
    if h.status_de(nova.rid) in ("solicitada", "autorizada"):  # libera o veiculo para o proximo teste
        h.cancelar(nova.rid, admin)


# --- envio e participantes --------------------------------------------------------------------------------
def test_contrato_do_envio_e_da_lista(cena: Cena) -> None:
    m = enviar(cena.rid, cena.dono, "linha 1\nlinha 2")
    assert set(m) == {"id", "requisicao_id", "autor_id", "texto", "enviada_em"}
    assert (m["requisicao_id"], m["autor_id"], m["texto"]) == (str(cena.rid), str(cena.dono), "linha 1\nlinha 2")
    enviar(cena.rid, cena.aut, "resposta")
    enviar(cena.rid, cena.admin, "terceira")
    for quem in (cena.dono, cena.aut, cena.admin):
        lista = listar(cena.rid, quem)
        assert [x["texto"] for x in lista] == ["linha 1\nlinha 2", "resposta", "terceira"]
        assert set(lista[0]) == {"id", "autor_id", "texto", "oculta", "enviada_em"}
        assert lista[0]["oculta"] is False


@pytest.mark.parametrize(
    ("papel", "ativo"),
    [("solicitante", True), ("vigilante", True), ("motorista", True), ("autorizador", False), ("admin", False)],
)
def test_nao_participante_nao_envia_nem_le(cena: Cena, papel: str, ativo: bool) -> None:
    intruso = h.criar_usuario("tmsg-intruso", papel, ativo=ativo)
    assert _codigo(ENVIAR, (cena.rid, intruso, "x")) == "AG067"
    assert _codigo(LISTAR, (cena.rid, intruso)) == "AG067"


def test_requisicao_ou_usuario_inexistente(cena: Cena) -> None:
    assert _codigo(ENVIAR, (uuid.uuid4(), cena.admin, "x")) == "AG067"
    assert _codigo(ENVIAR, (None, cena.admin, "x")) == "AG067"
    assert _codigo(ENVIAR, (cena.rid, uuid.uuid4(), "x")) == "AG067"
    assert _codigo(LISTAR, (uuid.uuid4(), cena.admin)) == "AG067"
    assert _codigo(LISTAR, (cena.rid, None)) == "AG067"


def test_dono_inativo_perde_o_acesso(cena: Cena) -> None:
    enviar(cena.rid, cena.dono)
    h.alterar_perfil(cena.dono, cena.admin, ativo=False)
    assert _codigo(LISTAR, (cena.rid, cena.dono)) == "AG067"


@pytest.mark.parametrize(
    "texto",
    [None, "", "   ", "\n\n", "a" * 501, "com\ttab", "com\rretorno"],
    ids=["nulo", "vazio", "espacos", "quebras", "longo", "tab", "cr"],
)
def test_texto_invalido(cena: Cena, texto: str | None) -> None:
    assert _codigo(ENVIAR, (cena.rid, cena.dono, texto)) == "23514"


def test_texto_no_limite(cena: Cena) -> None:
    assert len(enviar(cena.rid, cena.dono, "ç" * 500)["texto"]) == 500


@pytest.mark.parametrize("fim", ["negada", "cancelada", "concluida"])
def test_encerrada_so_leitura(cena: Cena, fim: str) -> None:
    enviar(cena.rid, cena.dono, "antes")
    if fim == "negada":
        h.negar(cena.rid, cena.aut)
    elif fim == "cancelada":
        h.cancelar(cena.rid, cena.dono)
    else:
        h.autorizar(cena.rid, cena.aut)
        h.iniciar(cena.rid, cena.aut)
        enviar(cena.rid, cena.dono, "em uso")
        h.concluir(cena.rid, cena.aut)
    assert _codigo(ENVIAR, (cena.rid, cena.dono, "depois")) == "AG068"
    assert textos(cena.rid, cena.dono)[0] == "antes"


def test_lista_limita_as_200_mais_recentes(cena: Cena) -> None:
    with h.reaplicando_migration() as c:  # transacao desfeita no fim
        for i in range(203):
            c.execute(ENVIAR, (cena.rid, cena.dono, f"m{i}"))
        # Horarios fixados: a ordem testada nao depende do relogio da maquina (a VM do Docker recua).
        c.execute("alter table public.mensagens_requisicao disable trigger trg_mensagens_requisicao_imutavel")
        c.execute(
            "update public.mensagens_requisicao set enviada_em = "
            "timestamptz '2026-01-01 00:00+00' + substr(texto, 2)::int * interval '1 second' "
            "where requisicao_id = %s",
            (cena.rid,),
        )
        (lista,) = c.execute(LISTAR, (cena.rid, cena.dono)).fetchone() or (None,)
    assert [m["texto"] for m in lista] == [f"m{i}" for i in range(3, 203)]


def test_recurso_desligado(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono)["id"]
    _flag("comunicacao_requisicao", False, cena.admin)
    assert _codigo(ENVIAR, (cena.rid, cena.dono, "x")) == "AG066"
    assert _codigo(LISTAR, (cena.rid, cena.dono)) == "AG066"
    assert _codigo(OCULTAR, (mid, cena.admin)) == "AG066"
    _flag("comunicacao_requisicao", True, cena.admin)
    assert textos(cena.rid, cena.dono) == ["oi"]  # desligar nunca apaga


# --- motorista --------------------------------------------------------------------------------------------
def test_motorista_ve_so_a_partir_da_designacao_e_perde_na_troca(cena: Cena) -> None:
    enviar(cena.rid, cena.dono, "antes de autorizar")
    assert _codigo(LISTAR, (cena.rid, cena.mot)) == "AG067"
    h.autorizar(cena.rid, cena.aut)
    enviar(cena.rid, cena.dono, "autorizada sem motorista")
    designar(cena.rid, cena.mot, cena.aut)
    assert textos(cena.rid, cena.mot) == []
    enviar(cena.rid, cena.dono, "para o primeiro")
    enviar(cena.rid, cena.mot, "do primeiro")
    assert textos(cena.rid, cena.mot) == ["para o primeiro", "do primeiro"]

    designar(cena.rid, cena.mot2, cena.aut)
    assert _codigo(LISTAR, (cena.rid, cena.mot)) == "AG067"
    assert _codigo(ENVIAR, (cena.rid, cena.mot, "x")) == "AG067"
    assert textos(cena.rid, cena.mot2) == []
    enviar(cena.rid, cena.aut, "para o segundo")
    assert textos(cena.rid, cena.mot2) == ["para o segundo"]
    assert len(textos(cena.rid, cena.dono)) == 5

    designar(cena.rid, cena.mot, cena.aut)  # volta: so desde a ultima designacao
    assert textos(cena.rid, cena.mot) == []
    enviar(cena.rid, cena.dono, "de volta")
    assert textos(cena.rid, cena.mot) == ["de volta"]


def test_motorista_designado_na_propria_autorizacao(cena: Cena) -> None:
    enviar(cena.rid, cena.dono, "antes")
    with h.conectar() as c:
        c.execute(
            "update public.requisicoes set status = 'autorizada', autorizado_por = %s, motorista_id = %s, "
            "motorista_alterado_por = %s where id = %s",
            (cena.aut, cena.mot, cena.aut, cena.rid),
        )
    enviar(cena.rid, cena.dono, "depois")
    assert textos(cena.rid, cena.mot) == ["depois"]


def test_motorista_sem_o_recurso_ou_removido(cena: Cena) -> None:
    h.autorizar(cena.rid, cena.aut)
    designar(cena.rid, cena.mot, cena.aut)
    enviar(cena.rid, cena.dono)
    _flag("motorista", False, cena.admin)
    assert _codigo(LISTAR, (cena.rid, cena.mot)) == "AG067"
    assert _codigo(ENVIAR, (cena.rid, cena.mot, "x")) == "AG067"
    _flag("motorista", True, cena.admin)
    assert textos(cena.rid, cena.mot) == ["oi"]
    designar(cena.rid, None, cena.aut)
    assert _codigo(LISTAR, (cena.rid, cena.mot)) == "AG067"


# --- ocultacao --------------------------------------------------------------------------------------------
def test_ocultar_esconde_o_texto_de_todos_e_audita_sem_conteudo(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono, "segredo-oculto")["id"]
    assert _rpc(OCULTAR, (mid, cena.admin)) == {"requisicao_id": str(cena.rid)}
    for quem in (cena.dono, cena.aut, cena.admin):
        (m,) = listar(cena.rid, quem)
        assert (m["texto"], m["oculta"]) == (None, True)
    assert _um("select texto from public.mensagens_requisicao where id = %s", (mid,)) == "segredo-oculto"
    with h.conectar() as c:
        linhas = c.execute(
            "select acao, ator_id, de, para, detalhes from public.auditoria "
            "where registro_id = %s and acao like 'mensagem\\_%%'",
            (cena.rid,),
        ).fetchall()
    ((acao, ator, de, para, detalhes),) = linhas  # o envio nao audita
    assert (acao, ator, de, para) == ("mensagem_ocultada", cena.admin, None, None)
    assert detalhes == {"recurso": "comunicacao_requisicao", "mensagem_id": mid}


def test_ocultar_recusas(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono)["id"]
    for quem in (cena.dono, cena.aut, cena.mot, None):
        assert _codigo(OCULTAR, (mid, quem)) == "AG002"
        assert _codigo(OCULTAR, (uuid.uuid4(), quem)) == "AG002"  # nao revela se existe
    assert _codigo(OCULTAR, (uuid.uuid4(), cena.admin)) == "AG067"
    _rpc(OCULTAR, (mid, cena.admin))
    assert _codigo(OCULTAR, (mid, cena.admin)) == "AG069"


def test_ocultar_requisicao_encerrada(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono)["id"]
    h.cancelar(cena.rid, cena.dono)
    assert _rpc(OCULTAR, (mid, cena.admin)) == {"requisicao_id": str(cena.rid)}


def test_ocultacao_simultanea_so_uma_persiste(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono)["id"]

    def tentar(_: int) -> str:
        try:
            _rpc(OCULTAR, (mid, cena.admin))
        except psycopg.Error as exc:
            return str(exc.sqlstate)
        return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(tentar, [1, 2])) == ["AG069", "ok"]


# --- concorrencia com a requisicao -------------------------------------------------------------------------
def _enviar_durante(cena: Cena, sql: str, params: tuple) -> str:
    """Envia enquanto outra transacao altera a requisicao: o envio espera o commit e reavalia."""

    def tentar() -> str:
        try:
            enviar(cena.rid, cena.dono, "concorrente")
        except psycopg.Error as exc:
            return str(exc.sqlstate)
        return "ok"

    assert h.DSN
    with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(h.DSN) as c:
        c.execute(sql, params)  # type: ignore[arg-type]
        futuro = pool.submit(tentar)
        time.sleep(0.5)
        assert not futuro.done(), "o envio deveria esperar a trava da requisicao"
        c.commit()
        return futuro.result(timeout=15)


def test_envio_concorrente_com_cancelamento_e_recusado(cena: Cena) -> None:
    sql = "update public.requisicoes set status = 'cancelada', cancelada_por = %s where id = %s"
    assert _enviar_durante(cena, sql, (cena.dono, cena.rid)) == "AG068"


def test_envio_concorrente_com_designacao_ja_vale_para_o_novo_motorista(cena: Cena) -> None:
    h.autorizar(cena.rid, cena.aut)
    sql = "update public.requisicoes set motorista_id = %s, motorista_alterado_por = %s where id = %s"
    assert _enviar_durante(cena, sql, (cena.mot, cena.aut, cena.rid)) == "ok"
    assert textos(cena.rid, cena.mot) == ["concorrente"]


# --- notificacoes -----------------------------------------------------------------------------------------
def _avisos(rid: uuid.UUID, *quem: uuid.UUID) -> list[tuple]:
    with h.conectar() as c:
        return c.execute(
            "select usuario_id, tipo from public.notificacoes where requisicao_id = %s "
            "and tipo like 'mensagem\\_%%' and lida_em is null and usuario_id = any(%s) order by usuario_id",
            (rid, list(quem)),
        ).fetchall()


def test_avisa_os_outros_participantes_uma_vez_enquanto_nao_lida(cena: Cena) -> None:
    vig = h.criar_usuario("tmsg-vig", "vigilante")
    h.autorizar(cena.rid, cena.aut)
    designar(cena.rid, cena.mot, cena.aut)
    todos = (cena.dono, cena.aut, cena.admin, cena.mot, cena.mot2, vig)

    enviar(cena.rid, cena.dono, "texto-que-nao-vaza")
    esperado = sorted(
        [(cena.aut, "mensagem_requisicao"), (cena.admin, "mensagem_requisicao"), (cena.mot, "mensagem_motorista")]
    )
    assert _avisos(cena.rid, *todos) == esperado
    enviar(cena.rid, cena.dono, "segunda")
    assert _avisos(cena.rid, *todos) == esperado  # uma nao lida por usuario e requisicao

    enviar(cena.rid, cena.mot, "do motorista")
    assert (cena.dono, "mensagem_requisicao") in _avisos(cena.rid, *todos)
    assert len(_avisos(cena.rid, *todos)) == 4

    with h.conectar() as c:
        linhas = c.execute(
            "select to_jsonb(n)::text, critica, email_status, push_status from public.notificacoes n "
            "where requisicao_id = %s and tipo like 'mensagem\\_%%'",
            (cena.rid,),
        ).fetchall()
    assert all("vaza" not in t and not critica and email is None for t, critica, email, _ in linhas)
    assert all(push in ("pendente", "enviando", "enviado", "falhou", "ignorado") for *_, push in linhas)


def test_depois_de_lida_avisa_de_novo(cena: Cena) -> None:
    enviar(cena.rid, cena.dono)
    nid = _um(
        "select id from public.notificacoes where requisicao_id = %s and usuario_id = %s "
        "and tipo = 'mensagem_requisicao'",
        (cena.rid, cena.aut),
    )
    _rpc("select public.marcar_notificacao_lida(%s, %s)", (cena.aut, nid))
    assert _avisos(cena.rid, cena.aut) == []
    enviar(cena.rid, cena.dono)
    assert _avisos(cena.rid, cena.aut) == [(cena.aut, "mensagem_requisicao")]


def test_motorista_antigo_nao_e_avisado(cena: Cena) -> None:
    h.autorizar(cena.rid, cena.aut)
    designar(cena.rid, cena.mot, cena.aut)
    designar(cena.rid, cena.mot2, cena.aut)
    enviar(cena.rid, cena.dono)
    assert _avisos(cena.rid, cena.mot, cena.mot2) == [(cena.mot2, "mensagem_motorista")]


def test_envios_simultaneos_geram_um_aviso(cena: Cena) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: enviar(cena.rid, cena.dono, f"p{i}"), range(4)))
    assert len(textos(cena.rid, cena.dono)) == 4
    assert _avisos(cena.rid, cena.aut) == [(cena.aut, "mensagem_requisicao")]


# --- marcador de atualizacao ------------------------------------------------------------------------------
def _marcador(c: "psycopg.Connection", uid: uuid.UUID, chave: str = "mensagens") -> str:
    row = c.execute("select public.atualizacoes_versao(%s) ->> %s", (uid, chave)).fetchone()
    assert row is not None
    return str(row[0])


@contextmanager
def _com_passado() -> Iterator["psycopg.Connection"]:
    """Transacao com rollback em que as linhas ja existentes recuam 1 h: o que o teste criar passa a ser o
    maximo, mesmo com o relogio da maquina recuando alguns segundos."""
    with h.reaplicando_migration() as c:
        for tabela, coluna in (("mensagens_requisicao", "enviada_em"), ("mensagens_ocultacoes", "ocultada_em")):
            c.execute(f"alter table public.{tabela} disable trigger trg_{tabela}_imutavel")  # type: ignore[arg-type]
            c.execute(f"update public.{tabela} set {coluna} = {coluna} - interval '1 hour'")  # type: ignore[arg-type]
            c.execute(f"alter table public.{tabela} enable always trigger trg_{tabela}_imutavel")  # type: ignore[arg-type]
        yield c


def test_marcador_de_mensagens(cena: Cena) -> None:
    vig = h.criar_usuario("tmsg-vig2", "vigilante")
    outro = h.criar_usuario("tmsg-outro")
    with _com_passado() as c:
        antes = _marcador(c, cena.dono), _marcador(c, cena.aut), _marcador(c, outro)
        c.execute(ENVIAR, (cena.rid, cena.dono, "x"))
        depois = _marcador(c, cena.dono), _marcador(c, cena.aut), _marcador(c, outro)
        assert depois[0] != antes[0] and depois[1] != antes[1] and depois[2] == antes[2]
        assert _marcador(c, vig) == "0"
        c.execute(
            "update public.configuracoes set comunicacao_requisicao = false, alterado_por = %s where id",
            (cena.admin,),
        )
        assert _marcador(c, cena.dono) == _marcador(c, cena.aut) == "0"


def test_ocultar_muda_so_o_marcador_de_mensagens(cena: Cena) -> None:
    mid = enviar(cena.rid, cena.dono)["id"]
    quem = (cena.dono, cena.aut, cena.admin)
    with _com_passado() as c:
        requisicoes = [_marcador(c, u, "requisicoes") for u in quem]
        mensagens = [_marcador(c, u) for u in quem]
        c.execute(OCULTAR, (mid, cena.admin))
        assert [_marcador(c, u, "requisicoes") for u in quem] == requisicoes
        assert all(_marcador(c, u) != antes for u, antes in zip(quem, mensagens, strict=True))


def test_expurgo_nao_muda_o_marcador_de_mensagens_da_equipe(cena: Cena) -> None:
    velha = enviar(cena.rid, cena.dono, "velha")["id"]
    with _com_passado() as c:
        c.execute(ENVIAR, (cena.rid, cena.dono, "recente"))
        _envelhecer(c, velha, "13 months")
        antes = _marcador(c, cena.aut)
        c.execute(EXPURGO)
        assert c.execute("select 1 from public.mensagens_requisicao where id = %s", (velha,)).fetchone() is None
        assert _marcador(c, cena.aut) == antes


@pytest.mark.parametrize("papel_do_dono", ["solicitante", "motorista"])
def test_avaliacao_nao_muda_o_marcador_do_motorista_de_outro(cena: Cena, papel_do_dono: str) -> None:
    """B2: o motorista so percebe 'viagem_avaliada' quando ele e o solicitante."""
    dono = h.criar_usuario("tmsg-aval", papel_do_dono)
    rid = _solicitada(dono, cena.admin)
    h.autorizar(rid, cena.aut)
    designar(rid, cena.mot, cena.aut)
    h.iniciar(rid, cena.aut)
    h.concluir(rid, cena.aut)
    with h.reaplicando_migration() as c:
        c.execute(
            "update public.configuracoes set avaliacao_viagem = true, alterado_por = %s where id", (cena.admin,)
        )
        quem = (cena.mot, dono, cena.aut)
        antes = [_marcador(c, u, "requisicoes") for u in quem]
        c.execute("select public.avaliar_viagem(%s, %s, 5::smallint, null)", (rid, dono))
        depois = [_marcador(c, u, "requisicoes") for u in quem]
    assert depois[0] == antes[0]  # motorista da viagem
    assert depois[1] != antes[1] and depois[2] != antes[2]  # solicitante (qualquer papel) e equipe


# --- imutabilidade, grants e expurgo ----------------------------------------------------------------------
@pytest.mark.parametrize("tabela", TABELAS)
@pytest.mark.parametrize("acao", ["delete from {}", "truncate {} cascade"])
def test_append_only(cena: Cena, tabela: str, acao: str) -> None:
    _rpc(OCULTAR, (enviar(cena.rid, cena.dono)["id"], cena.admin))
    with pytest.raises(psycopg.Error) as exc:
        with h.conectar() as c:
            c.execute(acao.format(tabela))  # type: ignore[arg-type]
    assert h.sqlstate(exc) == "AG003"


@pytest.mark.parametrize(
    "sql",
    [
        "update public.mensagens_requisicao set texto = 'outro'",
        "update public.mensagens_ocultacoes set ocultada_em = now()",
    ],
)
def test_sem_update(cena: Cena, sql: str) -> None:
    _rpc(OCULTAR, (enviar(cena.rid, cena.dono)["id"], cena.admin))
    for marcador in ("", "1"):
        with pytest.raises(psycopg.Error) as exc:
            with h.conectar() as c, c.transaction():
                c.execute("select set_config('sisveiculos.expurgo_mensagens', %s, true)", (marcador,))
                c.execute(sql)  # type: ignore[arg-type]
        assert h.sqlstate(exc) == "AG003"


@pytest.mark.parametrize("papel", ["anon", "authenticated", "service_role"])
@pytest.mark.parametrize(
    "sql",
    [f"{verbo} {tabela}" for tabela in TABELAS for verbo in ("select * from", "delete from")],
)
def test_sem_acesso_direto(papel: str, sql: str) -> None:
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel) as c:
            c.execute(sql)  # type: ignore[arg-type]
    assert h.sqlstate(exc) == "42501"


@pytest.mark.parametrize("papel", ["anon", "authenticated"])
@pytest.mark.parametrize(
    ("sql", "n"), [(ENVIAR, 3), (LISTAR, 2), (OCULTAR, 2), (EXPURGO, 0)], ids=["enviar", "listar", "ocultar", "expurgo"]
)
def test_api_publica_nao_chama_rpc(papel: str, sql: str, n: int) -> None:
    params = (uuid.uuid4(), uuid.uuid4(), "x")[:n]
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel) as c:
            c.execute(sql, params)  # type: ignore[arg-type]
    assert h.sqlstate(exc) == "42501"


def _envelhecer(c: "psycopg.Connection", mid: str, idade: str) -> None:
    """So para o teste: gatilho desligado dentro da transacao com rollback."""
    c.execute("alter table public.mensagens_requisicao disable trigger trg_mensagens_requisicao_imutavel")
    c.execute(
        "update public.mensagens_requisicao set enviada_em = now() - %s::interval where id = %s", (idade, mid)
    )
    c.execute("alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_imutavel")


def _recusa(c: "psycopg.Connection", sql: str, *params: object) -> str | None:
    with pytest.raises(psycopg.Error) as exc:
        with c.transaction():
            c.execute(sql, params)  # type: ignore[arg-type]
    return h.sqlstate(exc)


def test_expurgo_apaga_vencidas_com_ocultacao_e_audita(cena: Cena) -> None:
    velha = enviar(cena.rid, cena.dono, "segredo-velho")["id"]
    nova = enviar(cena.rid, cena.dono, "nova")["id"]
    for mid in (velha, nova):
        _rpc(OCULTAR, (mid, cena.admin))
    with h.reaplicando_migration() as c:
        _envelhecer(c, velha, "12 months 1 day")
        _envelhecer(c, nova, "11 months")
        sql = "select public.atualizacoes_versao(%s) ->> 'requisicoes'"
        antes = c.execute(sql, (cena.admin,)).fetchone()
        c.execute("set local role service_role")
        (n,) = c.execute(EXPURGO).fetchone() or (None,)
        c.execute("reset role")
        assert isinstance(n, int) and n >= 1
        for tabela, coluna in (("mensagens_requisicao", "id"), ("mensagens_ocultacoes", "mensagem_id")):
            restam = c.execute(
                f"select {coluna}::text from public.{tabela} where {coluna} = any(%s::uuid[])",  # type: ignore[arg-type]
                ([velha, nova],),
            ).fetchall()
            assert restam == [(nova,)], tabela
        linha = c.execute(
            "select tabela, registro_id, ator_id, detalhes from public.auditoria "
            "where acao = 'mensagem_expurgada' order by id desc limit 1"
        ).fetchone()
        assert linha is not None and linha[:3] == ("requisicoes", None, None)
        assert set(linha[3]) == {"recurso", "mensagens", "ocultacoes", "corte"}
        assert linha[3]["mensagens"] == n and linha[3]["ocultacoes"] >= 1
        assert "segredo" not in json.dumps(linha[3])
        assert c.execute(sql, (cena.admin,)).fetchone() == antes
        # marcador desligado ao sair; ligado a mao, nao libera linha recente
        assert _recusa(c, "delete from public.mensagens_ocultacoes where mensagem_id = %s", nova) == "AG003"
        c.execute(MARCADOR)
        assert _recusa(c, "delete from public.mensagens_ocultacoes where mensagem_id = %s", nova) == "AG003"
        assert _recusa(c, "delete from public.mensagens_requisicao where id = %s", nova) == "AG003"


def test_backend_nao_forja_as_acoes() -> None:
    for acao in ("mensagem_ocultada", "mensagem_expurgada"):
        with pytest.raises(psycopg.Error) as exc:
            with h.conectar() as c:
                c.execute("select public.registrar_auditoria('requisicoes', null, %s, null)", (acao,))
        assert h.sqlstate(exc) == "AG003"


def test_job_mensal() -> None:
    with h.conectar() as c:
        if not c.execute("select 1 from pg_extension where extname = 'pg_cron'").fetchone():
            pytest.skip("pg_cron indisponivel neste banco: a migration so avisa")
        jobs = c.execute("select schedule, command from cron.job where jobname = 'expurgar-mensagens'").fetchall()
    assert jobs == [("47 3 1 * *", "select public.expurgar_mensagens()")]


# --- flag, exportacao e migrations ------------------------------------------------------------------------
def test_flag_so_admin_auditada_e_fora_da_exportacao(admin: uuid.UUID) -> None:
    sol = h.criar_usuario("tmsg-semperm")
    with pytest.raises(psycopg.Error) as exc:
        _flag("comunicacao_requisicao", False, sol)
    assert h.sqlstate(exc) == "AG002"
    filtro = (
        "select count(*) from public.auditoria where acao = 'configuracao_alterada' "
        "and detalhes ->> 'recurso' = 'comunicacao_requisicao'"
    )
    antes = int(_um(filtro))  # type: ignore[call-overload]
    _flag("comunicacao_requisicao", False, admin)
    assert int(_um(filtro)) == antes + 1  # type: ignore[call-overload]
    assert not _um("select 'comunicacao_requisicao' = any (privado.dados_colunas('configuracoes'))")
    exportado = _um("select public.exportar_dados(%s)", (admin,))
    assert isinstance(exportado, dict)
    assert not {"mensagens_requisicao", "mensagens_ocultacoes"} & set(exportado["tabelas"])


def test_migrations_idempotentes() -> None:
    with h.reaplicando_migration() as c:
        for _ in range(2):
            for sql in MIGRATIONS:
                c.execute(sql)  # type: ignore[arg-type]
