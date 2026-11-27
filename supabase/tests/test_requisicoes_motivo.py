"""Testes da migration 20261209120000_requisicoes_motivo.

requisicoes.motivo: text nulo; CHECK ck_requisicoes_motivo (nulo, ou negada/cancelada com texto nao branco e
ate 500 caracteres); imutavel apos o estado terminal (requisicoes_validar congela a linha inteira, AG001);
fora da auditoria (texto livre); sem acesso da API (RLS/grants); trafega na exportacao/importacao.
A obrigatoriedade nas novas negativas/cancelamentos e do Flask: o banco aceita motivo nulo (linhas antigas).

Somente banco local/dev DESCARTAVEL (ver dbhelpers.py). Rodar sem paralelismo.

    pytest supabase/tests/test_requisicoes_motivo.py -m db_local -p no:xdist
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h  # noqa: E402
from test_dados_exportar_importar import (  # noqa: E402
    arquivo,
    autorizador,
    exportar,
    importar,
    requisicao_arq,
    veiculo_arq,
)

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

CHECK = "ck_requisicoes_motivo"
VIOLA_CHECK = "23514"
ENCERRADA = "AG001"
SEM_PRIVILEGIO = "42501"


@dataclass(frozen=True)
class Atores:
    dono: uuid.UUID
    autorizador: uuid.UUID
    admin: uuid.UUID


@pytest.fixture
def atores() -> Atores:
    # O autorizador em cache do modulo de dados pode ter sido removido ou desativado por testes que
    # rodam entre os dois arquivos (ex.: limpeza): requisicao_arq precisa de um ativo.
    autorizador.cache_clear()
    return Atores(
        dono=h.criar_usuario("dono-motivo"),
        autorizador=h.criar_usuario("aut-motivo", "autorizador"),
        admin=h.criar_usuario("adm-motivo", "admin"),
    )


def _solicitada(a: Atores) -> uuid.UUID:
    vid = h.novo_veiculo(a.admin)
    with h.conectar() as c:
        return h.inserir_requisicao(c, a.dono, vid)


def _negar(rid: uuid.UUID, por: uuid.UUID, motivo: str | None) -> None:
    with h.conectar() as c:
        c.execute(
            "update public.requisicoes set status = 'negada', autorizado_por = %s, motivo = %s "
            "where id = %s",
            (por, motivo, rid),
        )


def _cancelar(rid: uuid.UUID, por: uuid.UUID, motivo: str | None) -> None:
    with h.conectar() as c:
        c.execute(
            "update public.requisicoes set status = 'cancelada', cancelada_por = %s, motivo = %s "
            "where id = %s",
            (por, motivo, rid),
        )


def _motivo(rid: uuid.UUID | str) -> str | None:
    with h.conectar() as c:
        row = c.execute("select motivo from public.requisicoes where id = %s", (rid,)).fetchone()
    assert row is not None
    return row[0]


def _restricao(exc: pytest.ExceptionInfo) -> str | None:
    return getattr(getattr(exc.value, "diag", None), "constraint_name", None)


# --- estrutura ---------------------------------------------------------------------
def test_coluna_text_nula_sem_default() -> None:
    with h.conectar() as c:
        row = c.execute(
            "select data_type, is_nullable, column_default from information_schema.columns "
            "where table_schema = 'public' and table_name = 'requisicoes' and column_name = 'motivo'"
        ).fetchone()
    assert row == ("text", "YES", None)


def test_check_existe_e_validado() -> None:
    with h.conectar() as c:
        row = c.execute(
            "select convalidated from pg_constraint "
            "where conrelid = 'public.requisicoes'::regclass and conname = %s and contype = 'c'",
            (CHECK,),
        ).fetchone()
    assert row == (True,)


def test_rls_ativo_e_coluna_fora_da_api() -> None:
    with h.conectar() as c:
        row = c.execute(
            "select relrowsecurity, "
            "has_column_privilege('anon', 'public.requisicoes', 'motivo', 'select'), "
            "has_column_privilege('authenticated', 'public.requisicoes', 'motivo', 'select'), "
            "has_column_privilege('authenticated', 'public.requisicoes', 'motivo', 'update') "
            "from pg_class where oid = 'public.requisicoes'::regclass"
        ).fetchone()
    assert row == (True, False, False, False)


@pytest.mark.parametrize("papel", ["anon", "authenticated"])
def test_api_nao_le_motivo(atores: Atores, papel: str) -> None:
    uid = atores.dono if papel == "authenticated" else None
    with pytest.raises(psycopg.Error) as exc, h.como(papel, uid) as c:
        c.execute("select motivo from public.requisicoes limit 1")
    assert h.sqlstate(exc) == SEM_PRIVILEGIO


# --- gravacao valida ---------------------------------------------------------------
def test_negar_com_motivo_multilinha(atores: Atores) -> None:
    rid = _solicitada(atores)
    texto = "Veículo reservado para a PU.\nRemarcar para amanhã."
    _negar(rid, atores.autorizador, texto)
    assert h.status_de(rid) == "negada"
    assert _motivo(rid) == texto


def test_solicitante_cancela_a_propria_com_motivo(atores: Atores) -> None:
    rid = _solicitada(atores)
    _cancelar(rid, atores.dono, "Reunião desmarcada.")
    assert h.status_de(rid) == "cancelada"
    assert _motivo(rid) == "Reunião desmarcada."


def test_autorizador_cancela_autorizada_com_motivo(atores: Atores) -> None:
    rid = _solicitada(atores)
    h.autorizar(rid, atores.autorizador)
    _cancelar(rid, atores.autorizador, "Veículo em manutenção.")
    assert (h.status_de(rid), _motivo(rid)) == ("cancelada", "Veículo em manutenção.")


def test_limite_de_500_caracteres_aceito(atores: Atores) -> None:
    rid = _solicitada(atores)
    _negar(rid, atores.autorizador, "é" * 500)  # caracteres, nao bytes
    assert _motivo(rid) == "é" * 500


def test_banco_aceita_negativa_sem_motivo(atores: Atores) -> None:
    """Obrigatoriedade e do Flask; o banco aceita nulo (linhas antigas e compatibilidade)."""
    rid = _solicitada(atores)
    h.negar(rid, atores.autorizador)
    assert (h.status_de(rid), _motivo(rid)) == ("negada", None)


# --- recusas do CHECK --------------------------------------------------------------
@pytest.mark.parametrize("texto", ["", "   ", "\n\t \r\n"])
def test_motivo_vazio_ou_so_brancos_recusado(atores: Atores, texto: str) -> None:
    rid = _solicitada(atores)
    with pytest.raises(psycopg.Error) as exc:
        _negar(rid, atores.autorizador, texto)
    assert h.sqlstate(exc) == VIOLA_CHECK and _restricao(exc) == CHECK
    assert h.status_de(rid) == "solicitada"


def test_motivo_acima_de_500_recusado(atores: Atores) -> None:
    rid = _solicitada(atores)
    with pytest.raises(psycopg.Error) as exc:
        _cancelar(rid, atores.dono, "x" * 501)
    assert h.sqlstate(exc) == VIOLA_CHECK and _restricao(exc) == CHECK
    assert h.status_de(rid) == "solicitada"


def test_motivo_em_solicitada_recusado(atores: Atores) -> None:
    rid = _solicitada(atores)
    with pytest.raises(psycopg.Error) as exc, h.conectar() as c:
        c.execute("update public.requisicoes set motivo = 'antes' where id = %s", (rid,))
    assert h.sqlstate(exc) == VIOLA_CHECK and _restricao(exc) == CHECK
    assert _motivo(rid) is None


def test_motivo_ao_autorizar_recusado(atores: Atores) -> None:
    rid = _solicitada(atores)
    with pytest.raises(psycopg.Error) as exc, h.conectar() as c:
        c.execute(
            "update public.requisicoes set status = 'autorizada', autorizado_por = %s, motivo = 'ok' "
            "where id = %s",
            (atores.autorizador, rid),
        )
    assert h.sqlstate(exc) == VIOLA_CHECK and _restricao(exc) == CHECK
    assert h.status_de(rid) == "solicitada"


# --- imutabilidade -----------------------------------------------------------------
@pytest.mark.parametrize("novo", ["Outro motivo", None])
def test_motivo_congelado_apos_negada(atores: Atores, novo: str | None) -> None:
    rid = _solicitada(atores)
    _negar(rid, atores.autorizador, "Original")
    with pytest.raises(psycopg.Error) as exc, h.conectar() as c:
        c.execute("update public.requisicoes set motivo = %s where id = %s", (novo, rid))
    assert h.sqlstate(exc) == ENCERRADA
    assert _motivo(rid) == "Original"


def test_motivo_nao_pode_ser_preenchido_depois_em_linha_antiga(atores: Atores) -> None:
    rid = _solicitada(atores)
    _cancelar(rid, atores.dono, None)
    with pytest.raises(psycopg.Error) as exc, h.conectar() as c:
        c.execute("update public.requisicoes set motivo = 'tardio' where id = %s", (rid,))
    assert h.sqlstate(exc) == ENCERRADA
    assert _motivo(rid) is None


# --- auditoria ---------------------------------------------------------------------
def test_auditoria_registra_transicao_sem_o_texto(atores: Atores) -> None:
    rid = _solicitada(atores)
    marca = f"motivo-secreto-{uuid.uuid4().hex[:8]}"
    _negar(rid, atores.autorizador, marca)
    with h.conectar() as c:
        linhas = c.execute(
            "select acao, de, para, detalhes::text from public.auditoria "
            "where tabela = 'requisicoes' and registro_id = %s order by id",
            (rid,),
        ).fetchall()
    assert ("transicao", "solicitada", "negada") in [(a, d, p) for a, d, p, _ in linhas]
    assert all(marca not in (det or "") and marca not in (p or "") for _, _, p, det in linhas)


# --- exportacao/importacao ---------------------------------------------------------
def test_exportacao_inclui_motivo(atores: Atores) -> None:
    rid = _solicitada(atores)
    _negar(rid, atores.autorizador, "Exportado")
    linhas = [r for r in exportar(atores.admin)["tabelas"]["requisicoes"] if r["id"] == str(rid)]
    assert len(linhas) == 1 and linhas[0]["motivo"] == "Exportado"


def test_importacao_grava_motivo_e_reimportacao_e_existente(atores: Atores) -> None:
    v = veiculo_arq()
    r = dict(requisicao_arq(atores.dono, v["id"], atores.admin, status="negada"), motivo="Importado\nok")
    ok = importar(arquivo(veiculos=[v], requisicoes=[r]), atores.admin, True)
    assert ok["erros"] == [] and ok["aplicado"] is True
    assert _motivo(r["id"]) == "Importado\nok"
    de_novo = importar(arquivo(requisicoes=[r]), atores.admin, True)
    assert de_novo["resumo"]["requisicoes"] == {"novos": 0, "existentes": 1, "conflitos": 0}


def test_importacao_de_arquivo_antigo_sem_a_chave(atores: Atores) -> None:
    v = veiculo_arq()
    r = requisicao_arq(atores.dono, v["id"], atores.admin, status="negada")
    assert "motivo" not in r
    ok = importar(arquivo(veiculos=[v], requisicoes=[r]), atores.admin, True)
    assert ok["erros"] == [] and ok["aplicado"] is True
    assert _motivo(r["id"]) is None


def test_importacao_respeita_o_check(atores: Atores) -> None:
    v = veiculo_arq()
    r = dict(requisicao_arq(atores.dono, v["id"], atores.admin), motivo="Concluida nao tem motivo")
    res = importar(arquivo(veiculos=[v], requisicoes=[r]), atores.admin, True)
    assert res["aplicado"] is False
    assert [e["mensagem"] for e in res["erros"]] == [f"Valor viola a regra {CHECK}."]
