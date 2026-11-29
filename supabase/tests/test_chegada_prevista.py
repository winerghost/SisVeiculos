"""Migration 20261212120000_chegada_prevista.sql: flag configuracoes.chegada_prevista.

Cobre: coluna boolean not null default false; exige trajeto_mapa (AG010 nos dois sentidos); auditoria com
ator; so admin ativo (AG002); fora da exportacao de dados.

Somente banco local/dev DESCARTAVEL (ver dbhelpers.py).

    pytest supabase/tests/test_chegada_prevista.py -m db_local -p no:xdist
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

CHAVE = "chegada_prevista"
MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "20261212120000_chegada_prevista.sql"
).read_text(encoding="utf-8")
FILTRO = "acao = 'configuracao_alterada' and detalhes ->> 'recurso' = %s"


def _flags() -> tuple[bool, bool]:
    """(trajeto_mapa, chegada_prevista)."""
    with h.conectar() as c:
        linha = c.execute("select trajeto_mapa, chegada_prevista from public.configuracoes").fetchone()
    assert linha is not None
    return bool(linha[0]), bool(linha[1])


def _definir(mapa: bool, chegada: bool, por: uuid.UUID | None) -> None:
    with h.conectar() as c:
        c.execute(
            "update public.configuracoes set trajeto_mapa = %s, chegada_prevista = %s, alterado_por = %s",
            (mapa, chegada, por),
        )


def _auditorias() -> int:
    with h.conectar() as c:
        linha = c.execute(f"select count(*) from public.auditoria where {FILTRO}", (CHAVE,)).fetchone()
    assert linha is not None
    return int(linha[0])


@pytest.fixture
def adm() -> uuid.UUID:
    return h.admin_ativo_qualquer() or h.criar_usuario("tchegada-admin", "admin")


@pytest.fixture(autouse=True)
def _isolado() -> Iterator[None]:
    por = h.admin_ativo_qualquer() or h.criar_usuario("tchegada-admin-cfg", "admin")
    orig = _flags()
    try:
        yield
    finally:
        if _flags() != orig:
            _definir(*orig, por)


def test_migration_nao_cria_dados_nem_mexe_em_exportacao() -> None:
    assert "add column if not exists chegada_prevista" in MIGRATION
    assert "create table" not in MIGRATION.lower()
    assert "create or replace function privado.dados_colunas" not in MIGRATION
    assert "notify pgrst, 'reload schema';" in MIGRATION


def test_coluna_boolean_not_null_default_false() -> None:
    with h.conectar() as c:
        assert c.execute(
            "select data_type, is_nullable, column_default from information_schema.columns "
            "where table_schema = 'public' and table_name = 'configuracoes' and column_name = %s",
            (CHAVE,),
        ).fetchone() == ("boolean", "NO", "false")


def test_exige_trajeto_mapa(adm: uuid.UUID) -> None:
    _definir(False, False, adm)
    with pytest.raises(psycopg.Error) as exc:
        _definir(False, True, adm)
    assert h.sqlstate(exc) == "AG010"
    assert _flags() == (False, False)


def test_nao_desliga_o_mapa_com_a_previsao_ligada(adm: uuid.UUID) -> None:
    _definir(True, True, adm)
    with pytest.raises(psycopg.Error) as exc:
        _definir(False, True, adm)
    assert h.sqlstate(exc) == "AG010"
    assert _flags() == (True, True)
    _definir(False, False, adm)  # as duas juntas pode
    assert _flags() == (False, False)


def test_alteracao_auditada(adm: uuid.UUID) -> None:
    _definir(True, False, adm)
    antes = _auditorias()
    _definir(True, True, adm)
    _definir(True, True, adm)  # sem mudanca nao audita
    assert _auditorias() == antes + 1


def test_so_admin_ativo_altera(adm: uuid.UUID) -> None:
    _definir(True, False, adm)
    sol = h.criar_usuario("tchegada-sol")
    for por in (sol, None):
        with pytest.raises(psycopg.Error) as exc:
            _definir(True, True, por)
        assert h.sqlstate(exc) == "AG002"
    assert _flags() == (True, False)


def test_fora_da_lista_de_exportacao() -> None:
    with h.conectar() as c:
        linha = c.execute("select privado.dados_colunas('configuracoes')").fetchone()
    assert linha is not None and CHAVE not in linha[0]
