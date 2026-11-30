"""Migration 20261213120000_avaliacao_viagem.sql: flag, tabela avaliacoes_viagem e RPC avaliar_viagem.

Cobre: flag desligada (AG062); so o dono ativo (AG063); so concluida (AG064); prazo de 7 dias (AG065);
uma por requisicao, inclusive em concorrencia (23505); CHECKs; append-only (AG003); grants; auditoria sem
nota nem comentario; flag auditada e so por admin; fora da exportacao.

Somente banco local/dev DESCARTAVEL (ver dbhelpers.py).

    pytest supabase/tests/test_avaliacao_viagem.py -m db_local -p no:xdist
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "20261213120000_avaliacao_viagem.sql"
).read_text(encoding="utf-8")
RPC = "select public.avaliar_viagem(%s, %s, %s::smallint, %s)"


def _ligar(valor: bool, por: uuid.UUID | None) -> None:
    with h.conectar() as c:
        c.execute(
            "update public.configuracoes set avaliacao_viagem = %s, alterado_por = %s", (valor, por)
        )


def _um(sql: str, params: tuple = ()) -> object:
    with h.conectar() as c:
        linha = c.execute(sql, params).fetchone()  # type: ignore[arg-type]
    assert linha is not None
    return linha[0]


@pytest.fixture
def adm() -> uuid.UUID:
    return h.admin_ativo_qualquer() or h.criar_usuario("tavalia-admin", "admin")


@pytest.fixture(autouse=True)
def _isolado(adm: uuid.UUID) -> Iterator[None]:
    original = bool(_um("select avaliacao_viagem from public.configuracoes"))
    _ligar(True, adm)
    try:
        yield
    finally:
        _ligar(original, adm)


@pytest.fixture
def viagem(adm: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """(requisicao concluida, dono)."""
    dono = h.criar_usuario("tavalia-sol", "solicitante")
    aut = h.criar_usuario("tavalia-aut", "autorizador")
    rid = _solicitar(dono, adm)
    h.autorizar(rid, aut)
    h.iniciar(rid, aut)
    h.concluir(rid, aut)
    return rid, dono


def _solicitar(dono: uuid.UUID, adm: uuid.UUID) -> uuid.UUID:
    veiculo = h.veiculo_livre(adm)
    with h.conectar() as c:
        return h.inserir_requisicao(c, dono, veiculo)


def _avaliar(rid: uuid.UUID, uid: uuid.UUID, nota: int = 4, comentario: str | None = "bom") -> None:
    # Grava de verdade (h.como sempre desfaz a transacao).
    with h.conectar() as c:
        c.execute("set role service_role")
        c.execute(RPC, (rid, uid, nota, comentario))


def _codigo(rid: uuid.UUID, uid: uuid.UUID, **kw: object) -> str | None:
    with pytest.raises(psycopg.Error) as exc:
        _avaliar(rid, uid, **kw)  # type: ignore[arg-type]
    return h.sqlstate(exc)


def _total(rid: uuid.UUID) -> int:
    return int(_um("select count(*) from public.avaliacoes_viagem where requisicao_id = %s", (rid,)))  # type: ignore[call-overload]


def test_grava_e_audita_sem_conteudo(viagem: tuple[uuid.UUID, uuid.UUID]) -> None:
    rid, dono = viagem
    _avaliar(rid, dono, 5, "segredo-do-comentario\nsegunda linha")
    assert _total(rid) == 1
    with h.conectar() as c:
        linhas = c.execute(
            "select ator_id, detalhes::text, de, para from public.auditoria "
            "where registro_id = %s and acao = 'viagem_avaliada'",
            (rid,),
        ).fetchall()
    assert [(a, de, para) for a, _, de, para in linhas] == [(dono, None, None)]
    assert "segredo" not in linhas[0][1] and "nota" not in linhas[0][1]


def test_uma_por_requisicao(viagem: tuple[uuid.UUID, uuid.UUID]) -> None:
    rid, dono = viagem
    _avaliar(rid, dono)
    assert _codigo(rid, dono) == "23505"
    assert _total(rid) == 1


def test_concorrencia_so_uma_persiste(viagem: tuple[uuid.UUID, uuid.UUID]) -> None:
    rid, dono = viagem

    def tentar(nota: int) -> str:
        try:
            _avaliar(rid, dono, nota)
        except psycopg.Error as exc:
            return str(exc.sqlstate)
        return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(tentar, [1, 5])) == ["23505", "ok"]
    assert _total(rid) == 1


def test_recusa_outro_usuario_e_inexistente(viagem: tuple[uuid.UUID, uuid.UUID]) -> None:
    rid, dono = viagem
    outro = h.criar_usuario("tavalia-outro", "solicitante")
    assert _codigo(rid, outro) == "AG063"
    assert _codigo(uuid.uuid4(), dono) == "AG063"
    assert _total(rid) == 0


def test_recusa_nao_concluida(adm: uuid.UUID) -> None:
    dono = h.criar_usuario("tavalia-aberta", "solicitante")
    rid = _solicitar(dono, adm)
    assert _codigo(rid, dono) == "AG064"


def test_recusa_depois_do_prazo(viagem: tuple[uuid.UUID, uuid.UUID]) -> None:
    rid, dono = viagem
    with h.reaplicando_migration() as c:  # transacao desfeita no fim: nada fica alterado
        c.execute("alter table public.requisicoes disable trigger user")  # data antiga, sem os gatilhos
        c.execute(
            "update public.requisicoes set saida_real_em = now() - interval '9 days', "
            "chegada_real_em = now() - interval '7 days 1 minute' where id = %s",
            (rid,),
        )
        with pytest.raises(psycopg.Error) as exc:
            with c.transaction():
                c.execute(RPC, (rid, dono, 4, None))
        assert exc.value.sqlstate == "AG065"


def test_desligada(viagem: tuple[uuid.UUID, uuid.UUID], adm: uuid.UUID) -> None:
    rid, dono = viagem
    _ligar(False, adm)
    assert _codigo(rid, dono) == "AG062"


@pytest.mark.parametrize(
    ("nota", "comentario"),
    [(0, None), (6, None), (3, ""), (3, "   "), (3, "a" * 301), (3, "com\ttabulacao")],
    ids=["zero", "seis", "vazio", "espacos", "longo", "controle"],
)
def test_checks(viagem: tuple[uuid.UUID, uuid.UUID], nota: int, comentario: str | None) -> None:
    rid, dono = viagem
    assert _codigo(rid, dono, nota=nota, comentario=comentario) == "23514"


@pytest.mark.parametrize(
    "sql",
    [
        "update public.avaliacoes_viagem set nota = 1",
        "delete from public.avaliacoes_viagem",
        "truncate public.avaliacoes_viagem",
    ],
    ids=["update", "delete", "truncate"],
)
def test_append_only(viagem: tuple[uuid.UUID, uuid.UUID], sql: str) -> None:
    _avaliar(*viagem)
    with pytest.raises(psycopg.Error) as exc:
        with h.conectar() as c:
            c.execute(sql)  # type: ignore[arg-type]
    assert h.sqlstate(exc) == "AG003"


@pytest.mark.parametrize("papel", ["anon", "authenticated", "service_role"])
def test_sem_escrita_direta(viagem: tuple[uuid.UUID, uuid.UUID], papel: str) -> None:
    rid, dono = viagem
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel, dono) as c:
            c.execute(
                "insert into public.avaliacoes_viagem (requisicao_id, usuario_id, nota) "
                "values (%s, %s, 5)",
                (rid, dono),
            )
    assert h.sqlstate(exc) == "42501"


@pytest.mark.parametrize("papel", ["anon", "authenticated"])
def test_api_publica_nao_le_nem_chama(viagem: tuple[uuid.UUID, uuid.UUID], papel: str) -> None:
    rid, dono = viagem
    for sql, params in (("select * from public.avaliacoes_viagem", ()), (RPC, (rid, dono, 5, None))):
        with pytest.raises(psycopg.Error) as exc:
            with h.como(papel, dono) as c:
                c.execute(sql, params)  # type: ignore[arg-type]
        assert h.sqlstate(exc) == "42501"


def test_flag_so_admin_e_auditada(adm: uuid.UUID) -> None:
    sol = h.criar_usuario("tavalia-semperm", "solicitante")
    with pytest.raises(psycopg.Error) as exc:
        _ligar(False, sol)
    assert h.sqlstate(exc) == "AG002"
    filtro = (
        "select count(*) from public.auditoria where acao = 'configuracao_alterada' "
        "and detalhes ->> 'recurso' = 'avaliacao_viagem'"
    )
    antes = int(_um(filtro))  # type: ignore[call-overload]
    _ligar(False, adm)
    assert int(_um(filtro)) == antes + 1  # type: ignore[call-overload]


def test_fora_da_exportacao_e_idempotente() -> None:
    assert not _um("select 'avaliacao_viagem' = any (privado.dados_colunas('configuracoes'))")
    assert "create or replace function privado.dados_colunas" not in MIGRATION
    with h.reaplicando_migration() as c:
        # Migrations posteriores acrescentaram acoes: volta a lista das 36 antes de reaplicar.
        h.retroceder_ck_auditoria(c, ("avaliacao_expurgada", "mensagem_ocultada", "mensagem_expurgada"))
        c.execute(MIGRATION)  # type: ignore[arg-type]
        c.execute(MIGRATION)  # type: ignore[arg-type]
