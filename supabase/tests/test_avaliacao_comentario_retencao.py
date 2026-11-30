"""Migration 20261213120100_avaliacao_comentario_retencao.sql: expurgo do comentario com mais de 12 meses.

Cobre: so o comentario vencido vira NULL (a nota fica); excecao ao append-only presa a funcao de expurgo
(marcador transacional, 12 meses, nada alem do comentario); auditoria so com contagem e corte; marcador de
atualizacao de tela inalterado; grants; job do pg_cron; idempotencia.

Quase tudo roda em transacao com rollback. Somente banco local/dev DESCARTAVEL (ver dbhelpers.py).

    pytest supabase/tests/test_avaliacao_comentario_retencao.py -m db_local -p no:xdist
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "20261213120100_avaliacao_comentario_retencao.sql"
).read_text(encoding="utf-8")
TABELA = "public.avaliacoes_viagem"
EXPURGO = "select public.expurgar_comentarios_avaliacao()"
MARCADOR = "select set_config('sisveiculos.expurgo_avaliacoes', '1', true)"
ULTIMA_AUDITORIA = (
    "select tabela, registro_id, ator_id, de, para, detalhes from public.auditoria "
    "where acao = 'avaliacao_expurgada' order by id desc limit 1"
)


def _um(c: "psycopg.Connection", sql: str, *params: object) -> object:
    row = c.execute(sql, params).fetchone()  # type: ignore[arg-type]
    assert row is not None
    return row[0]


def _concluida(admin: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """(requisicao concluida, dono), gravadas de verdade."""
    dono = h.criar_usuario("texp-sol")
    aut = h.criar_usuario("texp-aut", "autorizador")
    veiculo = h.veiculo_livre(admin)
    with h.conectar() as c:
        rid = h.inserir_requisicao(c, dono, veiculo)
    h.autorizar(rid, aut)
    h.iniciar(rid, aut)
    h.concluir(rid, aut)
    return rid, dono


class Cena:
    def __init__(self, conn: "psycopg.Connection", admin: uuid.UUID) -> None:
        self.conn = conn
        self.admin = admin

    def avaliar(self, viagem: tuple[uuid.UUID, uuid.UUID], comentario: str | None, idade: str) -> uuid.UUID:
        """Avalia (RPC) e envelhece a linha; o gatilho e desligado so nesta transacao."""
        rid, dono = viagem
        self.conn.execute(
            "select public.avaliar_viagem(%s, %s, 4::smallint, %s)", (rid, dono, comentario)
        )
        self.conn.execute(f"alter table {TABELA} disable trigger trg_avaliacoes_viagem_imutavel")
        self.conn.execute(
            f"update {TABELA} set registrada_em = now() - %s::interval where requisicao_id = %s",
            (idade, rid),
        )
        self.conn.execute(
            f"alter table {TABELA} enable always trigger trg_avaliacoes_viagem_imutavel"
        )
        return rid

    def linha(self, rid: uuid.UUID) -> tuple:
        row = self.conn.execute(
            f"select nota, comentario from {TABELA} where requisicao_id = %s", (rid,)
        ).fetchone()
        assert row is not None
        return tuple(row)

    def recusa(self, sql: str, *params: object) -> str | None:
        with pytest.raises(psycopg.Error) as exc:
            with self.conn.transaction():
                self.conn.execute(sql, params)  # type: ignore[arg-type]
        return h.sqlstate(exc)


@pytest.fixture
def admin() -> uuid.UUID:
    return h.admin_ativo_qualquer() or h.criar_usuario("texp-admin", "admin")


@contextmanager
def cena(admin: uuid.UUID) -> Iterator[Cena]:
    """Transacao com rollback e a flag ligada (crie os dados persistentes ANTES de entrar)."""
    with h.reaplicando_migration() as conn:
        conn.execute(
            "update public.configuracoes set avaliacao_viagem = true, alterado_por = %s where id",
            (admin,),
        )
        yield Cena(conn, admin)


def test_anula_so_comentario_vencido_mantem_nota_e_audita(admin: uuid.UUID) -> None:
    v1, v2, v3 = _concluida(admin), _concluida(admin), _concluida(admin)
    with cena(admin) as c:
        velha = c.avaliar(v1, "segredo-velho", "12 months 1 day")
        nova = c.avaliar(v2, "recente", "11 months")
        sem = c.avaliar(v3, None, "13 months")
        c.conn.execute("set local role service_role")
        n = _um(c.conn, EXPURGO)
        c.conn.execute("reset role")
        assert isinstance(n, int) and n >= 1
        assert c.linha(velha) == (4, None)
        assert c.linha(nova) == (4, "recente")
        assert c.linha(sem) == (4, None)

        linha = c.conn.execute(ULTIMA_AUDITORIA).fetchone()
        assert linha is not None and linha[:5] == ("requisicoes", None, None, None, None)
        detalhes = linha[5]
        assert set(detalhes) == {"recurso", "comentarios", "corte"}
        assert detalhes["recurso"] == "avaliacao_viagem" and detalhes["comentarios"] == n
        assert "segredo" not in json.dumps(detalhes) and str(velha) not in json.dumps(detalhes)

        # marcador desligado ao sair: o UPDATE direto volta a ser recusado
        assert _um(c.conn, "select current_setting('sisveiculos.expurgo_avaliacoes', true)") in ("", None)
        assert c.recusa(f"update {TABELA} set comentario = null where requisicao_id = %s", nova) == "AG003"
        assert _um(c.conn, EXPURGO) == 0  # nada sobrou: audita zero


def test_sem_marcador_ate_a_linha_vencida_e_imutavel(admin: uuid.UUID) -> None:
    v = _concluida(admin)
    with cena(admin) as c:
        rid = c.avaliar(v, "texto", "13 months")
        assert c.recusa(f"update {TABELA} set comentario = null where requisicao_id = %s", rid) == "AG003"
        assert c.recusa(f"delete from {TABELA} where requisicao_id = %s", rid) == "AG003"


def test_marcador_nao_libera_linha_recente(admin: uuid.UUID) -> None:
    v = _concluida(admin)
    with cena(admin) as c:
        rid = c.avaliar(v, "texto", "11 months")
        c.conn.execute(MARCADOR)
        assert c.recusa(f"update {TABELA} set comentario = null where requisicao_id = %s", rid) == "AG003"
        assert c.linha(rid) == (4, "texto")


@pytest.mark.parametrize(
    "alteracao",
    [
        "nota = 1",
        "comentario = 'outro'",
        "comentario = null, nota = 1",
        "comentario = null, registrada_em = now()",
        "comentario = null, usuario_id = gen_random_uuid()",
        "comentario = null, requisicao_id = gen_random_uuid()",
    ],
)
def test_marcador_so_permite_anular_o_comentario(admin: uuid.UUID, alteracao: str) -> None:
    v = _concluida(admin)
    with cena(admin) as c:
        rid = c.avaliar(v, "texto", "13 months")
        c.conn.execute(MARCADOR)
        assert c.recusa(f"update {TABELA} set {alteracao} where requisicao_id = %s", rid) == "AG003"
        assert c.linha(rid) == (4, "texto")


@pytest.mark.parametrize("sql", [f"delete from {TABELA}", f"truncate {TABELA}"], ids=["delete", "truncate"])
def test_marcador_nao_libera_delete_nem_truncate(admin: uuid.UUID, sql: str) -> None:
    v = _concluida(admin)
    with cena(admin) as c:
        c.avaliar(v, "texto", "13 months")
        c.conn.execute(MARCADOR)
        assert c.recusa(sql) == "AG003"


@pytest.mark.parametrize(
    ("papel", "sql"),
    [
        ("anon", EXPURGO),
        ("authenticated", EXPURGO),
        ("service_role", f"update {TABELA} set comentario = null"),
        ("service_role", f"delete from {TABELA}"),
    ],
)
def test_grants(papel: str, sql: str) -> None:
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel) as c:
            c.execute(MARCADOR)  # o marcador sozinho nao da privilegio algum
            c.execute(sql)  # type: ignore[arg-type]
    assert h.sqlstate(exc) == "42501"


def test_nao_muda_o_marcador_de_requisicoes(admin: uuid.UUID) -> None:
    v = _concluida(admin)
    with cena(admin) as c:
        c.avaliar(v, "texto", "13 months")
        sql = "select public.atualizacoes_versao(%s) ->> 'requisicoes'"
        antes = _um(c.conn, sql, admin)
        c.conn.execute(EXPURGO)
        assert _um(c.conn, sql, admin) == antes


def test_backend_nao_forja_a_acao() -> None:
    with pytest.raises(psycopg.Error) as exc:
        with h.conectar() as c:
            c.execute("select public.registrar_auditoria('requisicoes', null, 'avaliacao_expurgada', null)")
    assert h.sqlstate(exc) == "AG003"


def test_job_mensal() -> None:
    with h.conectar() as c:
        if not c.execute("select 1 from pg_extension where extname = 'pg_cron'").fetchone():
            pytest.skip("pg_cron indisponivel neste banco: a migration so avisa")
        jobs = c.execute(
            "select schedule, command from cron.job where jobname = 'expurgar-comentarios-avaliacao'"
        ).fetchall()
    assert jobs == [("43 3 1 * *", "select public.expurgar_comentarios_avaliacao()")]


def test_migration_idempotente() -> None:
    with h.reaplicando_migration() as c:
        # 20261214120100 acrescentou duas acoes: volta a lista das 37 antes de reaplicar.
        h.retroceder_ck_auditoria(c, ("mensagem_ocultada", "mensagem_expurgada"))
        c.execute(MIGRATION)  # type: ignore[arg-type]
        c.execute(MIGRATION)  # type: ignore[arg-type]
