"""Testes das migrations 20261211120000 (tabela), 20261211120100 (RPC) e 20261211120200 (expurgo) do
trajeto no mapa.

Somente banco local/dev DESCARTAVEL (ver dbhelpers.py). Quase tudo roda em UMA transacao com rollback; so a
concorrencia e a importacao gravam de verdade (a flag volta ao estado original no fim).

    pytest supabase/tests/test_requisicoes_trajetos.py -m db_local -p no:xdist
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

import dbhelpers as h  # noqa: E402

pytestmark = [
    pytest.mark.db_local,
    pytest.mark.skipif(not h.DSN, reason="banco de teste nao liberado (ver aviso de dbhelpers)"),
]

NEGADO = "42501"
INVALIDO = "22023"
INDICE = "ux_requisicoes_veiculo_aberta"
TABELA = "public.requisicoes_trajetos"
# Origem aproximada (3 casas); destino com 6 casas.
LAT_O, LON_O, LAT_D, LON_D = "-10.184", "-48.333", "-10.249132", "-48.324287"
GEOMETRIA = "_p~iF~ps|U_ulLnnqC"
_MIG = Path(__file__).resolve().parents[1] / "migrations"
MIGRATIONS = [
    (_MIG / n).read_text(encoding="utf-8")
    for n in (
        "20261211120000_requisicoes_trajetos.sql",
        "20261211120100_criar_requisicao_com_trajeto.sql",
        "20261211120200_trajetos_retencao_12_meses.sql",
    )
]
PARAMETROS = [
    "p_usuario_id", "p_nome_solicitante", "p_unidade", "p_hora_saida", "p_trajeto", "p_observacao",
    "p_veiculo_id", "p_origem_rotulo", "p_origem_latitude", "p_origem_longitude", "p_destino_rotulo",
    "p_destino_latitude", "p_destino_longitude", "p_distancia_m", "p_duracao_s", "p_geometria", "p_provedor",
]  # fmt: skip
_TIPOS = {
    "p_usuario_id": "uuid", "p_unidade": "public.unidade", "p_hora_saida": "timestamptz", "p_veiculo_id": "uuid",
    "p_origem_latitude": "numeric", "p_origem_longitude": "numeric", "p_destino_latitude": "numeric",
    "p_destino_longitude": "numeric", "p_distancia_m": "integer", "p_duracao_s": "integer",
}  # fmt: skip
CHAMADA = (
    "select public.criar_requisicao_com_trajeto("
    + ", ".join(f"{p} => %({p})s::{_TIPOS.get(p, 'text')}" for p in PARAMETROS)
    + ")"
)


def dados(usuario: uuid.UUID, veiculo: uuid.UUID, **troca: object) -> dict[str, object]:
    base: dict[str, object] = {
        "p_usuario_id": usuario,
        "p_nome_solicitante": "Teste",
        "p_unidade": "UEA",
        "p_hora_saida": "2099-01-01T12:00:00+00:00",
        "p_trajeto": "Rua A, Centro → Avenida B (9 km, ~15 min)",
        "p_observacao": None,
        "p_veiculo_id": veiculo,
        "p_origem_rotulo": "Rua A, Centro, Palmas",
        "p_origem_latitude": LAT_O,
        "p_origem_longitude": LON_O,
        "p_destino_rotulo": "Avenida B, 104 Norte, Palmas",
        "p_destino_latitude": LAT_D,
        "p_destino_longitude": LON_D,
        "p_distancia_m": 9000,
        "p_duracao_s": 900,
        "p_geometria": GEOMETRIA,
        "p_provedor": "openrouteservice",
    }
    assert set(troca) <= set(base)
    return base | troca


def chamar(c: "psycopg.Connection", **kw: object) -> dict:
    row = c.execute(CHAMADA, kw).fetchone()
    assert row is not None
    return row[0]


def _um(c: "psycopg.Connection", sql: str, *params: object) -> object:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def _flag(c: "psycopg.Connection", valor: bool, por: uuid.UUID) -> None:
    c.execute(
        "update public.configuracoes set trajeto_mapa = %s, alterado_por = %s where id",
        (valor, por),
    )


class Cena:
    """Dados de apoio (persistem) e a transacao do teste (rollback ao sair), com a flag ligada."""

    def __init__(self, conn: "psycopg.Connection", ligado: bool) -> None:
        self.conn = conn
        self.admin = h.admin_ativo_qualquer() or h.criar_usuario("trj-admin", "admin")
        self.sol = h.criar_usuario("trj-sol")
        # Antes de ligar a flag: ela prende locks que outra conexao (h.novo_veiculo) esperaria.
        self.veiculo = h.novo_veiculo(self.admin)
        self.outro_veiculo = h.novo_veiculo(self.admin)
        _flag(conn, ligado, self.admin)

    def criar(self, **troca: object) -> uuid.UUID:
        return uuid.UUID(chamar(self.conn, **dados(self.sol, self.veiculo, **troca))["id"])

    def recusa(self, sql: str, *params: object) -> str | None:
        """SQLSTATE da recusa, dentro de savepoint (a transacao do teste continua utilizavel)."""
        with pytest.raises(psycopg.Error) as exc:
            with self.conn.transaction():
                self.conn.execute(sql, params)
        return h.sqlstate(exc)

    def total(self, rid: uuid.UUID) -> object:
        return _um(self.conn, f"select count(*) from {TABELA} where requisicao_id = %s", rid)

    def envelhecer(self, rid: uuid.UUID, idade: str) -> None:
        """So para o teste: gatilho de imutabilidade desligado na transacao (desfeita no fim)."""
        self.conn.execute(f"alter table {TABELA} disable trigger trg_requisicoes_trajetos_imutavel")
        self.conn.execute(
            f"update {TABELA} set registrado_em = now() - %s::interval where requisicao_id = %s",
            (idade, rid),
        )
        self.conn.execute(
            f"alter table {TABELA} enable always trigger trg_requisicoes_trajetos_imutavel"
        )


@contextmanager
def cena(ligado: bool = True) -> Iterator[Cena]:
    assert h.DSN
    with psycopg.connect(h.DSN) as conn:
        try:
            yield Cena(conn, ligado)
        finally:
            conn.rollback()


@pytest.fixture
def flag_gravada() -> Iterator[uuid.UUID]:
    """Liga a flag de verdade (commit) e devolve ao estado original no fim."""
    admin = h.admin_ativo_qualquer() or h.criar_usuario("trj-admin", "admin")
    with h.conectar() as c:
        original = bool(_um(c, "select trajeto_mapa from public.configuracoes where id"))
        _flag(c, True, admin)
    try:
        yield admin
    finally:
        with h.conectar() as c:
            _flag(c, original, admin)


# --- RLS e grants ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("papel", ["anon", "authenticated"])
@pytest.mark.parametrize(
    "sql",
    [
        f"select * from {TABELA}",
        f"insert into {TABELA} (requisicao_id) values (gen_random_uuid())",
        f"update {TABELA} set distancia_m = 1",
        f"delete from {TABELA}",
        "select public.expurgar_trajetos_vencidos()",
    ],
)
def test_api_nao_acessa_nada(papel: str, sql: str) -> None:
    uid = h.criar_usuario("trj-api", "admin") if papel == "authenticated" else None
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel, uid) as c:
            c.execute(sql)
    assert h.sqlstate(exc) == NEGADO


@pytest.mark.parametrize("papel", ["anon", "authenticated"])
def test_api_nao_executa_a_rpc(papel: str) -> None:
    with pytest.raises(psycopg.Error) as exc:
        with h.como(papel) as c:
            chamar(c, **dados(uuid.uuid4(), uuid.uuid4()))
    assert h.sqlstate(exc) == NEGADO


def test_service_role_so_select() -> None:
    with h.conectar() as c:
        privs = {
            p: _um(c, f"select has_table_privilege('service_role', '{TABELA}', %s)", p)
            for p in ("select", "insert", "update", "delete", "truncate", "references", "trigger")
        }
    assert privs.pop("select") is True
    assert not any(privs.values()), privs


def test_service_role_executa_a_rpc_e_le() -> None:
    with cena() as c:
        c.conn.execute("set local role service_role")
        rid = c.criar()
        assert c.total(rid) == 1


def test_rls_ligado_com_negacao_explicita() -> None:
    with h.conectar() as c:
        assert (
            _um(c, f"select relrowsecurity from pg_class where oid = '{TABELA}'::regclass") is True
        )
        politicas = c.execute(
            "select policyname, qual, with_check from pg_policies "
            "where schemaname = 'public' and tablename = 'requisicoes_trajetos'"
        ).fetchall()
    assert politicas == [("requisicoes_trajetos_sem_acesso_api", "false", "false")]


def test_funcoes_internas_nao_executaveis_pela_api() -> None:
    with h.conectar() as c:
        for fn in ("validar", "auditar", "proteger"):
            for papel in h.PAPEIS_API:
                sql = "select has_function_privilege(%s::name, %s::regprocedure, 'execute')"
                assert _um(c, sql, papel, f"public.requisicoes_trajetos_{fn}()") is False, (
                    fn,
                    papel,
                )


# --- RPC ------------------------------------------------------------------------------------------------
def test_assinatura_da_rpc() -> None:
    with h.conectar() as c:
        linhas = c.execute(
            "select proargnames, prosecdef, proconfig from pg_proc where proname = 'criar_requisicao_com_trajeto'"
        ).fetchall()
    assert len(linhas) == 1
    assert linhas[0][0] == PARAMETROS and linhas[0][1] is True and 'search_path=""' in linhas[0][2]


def test_cria_requisicao_e_trajeto_e_devolve_so_a_requisicao() -> None:
    with cena() as c:
        linha = chamar(c.conn, **dados(c.sol, c.veiculo, p_observacao="obs"))
        colunas = {
            r[0]
            for r in c.conn.execute(
                "select column_name from information_schema.columns "
                "where table_schema = 'public' and table_name = 'requisicoes'"
            )
        }
        assert set(linha) == colunas
        assert linha["status"] == "solicitada" and linha["usuario_id"] == str(c.sol)
        assert linha["observacao"] == "obs" and linha["veiculo_id"] == str(c.veiculo)
        t = c.conn.execute(
            "select origem_rotulo, origem_latitude::text, origem_longitude::text, destino_rotulo, "
            "destino_latitude::text, destino_longitude::text, distancia_m, duracao_s, geometria, provedor "
            f"from {TABELA} where requisicao_id = %s",
            (linha["id"],),
        ).fetchone()
        assert t == (
            "Rua A, Centro, Palmas", LAT_O + "000", LON_O + "000", "Avenida B, 104 Norte, Palmas", LAT_D, LON_D,
            9000, 900, GEOMETRIA, "openrouteservice",
        )  # fmt: skip
        assert _um(c.conn, "select current_setting('sisveiculos.registro_trajeto', true)") in (
            "",
            None,
        )


def test_flag_desligada_recusa_ag047_e_nao_grava() -> None:
    with cena(ligado=False) as c:
        with pytest.raises(psycopg.Error) as exc:
            with c.conn.transaction():
                c.criar()
        assert h.sqlstate(exc) == "AG047"
        assert (
            _um(c.conn, "select count(*) from public.requisicoes where veiculo_id = %s", c.veiculo)
            == 0
        )


@pytest.mark.parametrize(
    "troca",
    [
        {"p_origem_rotulo": None},
        {"p_origem_rotulo": "   "},
        {"p_origem_rotulo": "x" * 201},
        {"p_destino_rotulo": "-10.184512, -48.333641"},
        {"p_destino_rotulo": "Local -10,18451; -48,33364"},
        {"p_destino_rotulo": "10° 11' 04\" S"},
        {"p_destino_rotulo": "10º 11’ S"},
        {"p_destino_rotulo": "lat -10.184 lon -48.333"},
        {"p_destino_rotulo": "10.184S48.333W"},
        {"p_destino_rotulo": "−10.18412−48.33371"},
        {"p_origem_rotulo": "10,18412 e depois 48,33371"},
        {"p_destino_rotulo": "10.18°"},
        {"p_destino_rotulo": "10,18 º S"},
        {"p_origem_rotulo": "10.18 Graus"},
        {"p_destino_rotulo": "HTTPS://exemplo.test/x"},
        {"p_destino_rotulo": "www.exemplo.test"},
        {"p_destino_rotulo": "maps.app.goo.gl/AbC"},
        {"p_origem_rotulo": "geo:-10,-48"},
        {"p_destino_rotulo": "linha\nquebrada"},
        {"p_origem_latitude": "90.001"},
        {"p_origem_longitude": "-180.001"},
        {"p_origem_latitude": "-10.1845"},
        {"p_origem_longitude": "-48.333001"},
        {"p_destino_latitude": "NaN"},
        {"p_destino_latitude": "1000"},
        {"p_destino_longitude": None},
        {"p_distancia_m": -1},
        {"p_distancia_m": 500001},
        {"p_duracao_s": -1},
        {"p_geometria": ""},
        {"p_geometria": "a" * 100001},
        {"p_geometria": None},
        {"p_provedor": "Open Route"},
        {"p_provedor": None},
    ],
)
def test_trajeto_invalido_e_atomico_e_nao_vaza_coordenadas(troca: dict[str, object]) -> None:
    with cena() as c:
        with pytest.raises(psycopg.Error) as exc:
            with c.conn.transaction():
                c.criar(**troca)
        assert h.sqlstate(exc) == INVALIDO
        d = exc.value.diag
        texto = f"{d.message_primary} {d.message_detail} {d.message_hint}"
        for coord in (LAT_O, LON_O, LAT_D, LON_D):
            assert coord not in texto
        # atomico: nem a requisicao nem a auditoria ficaram, e o veiculo continua livre
        assert (
            _um(c.conn, "select count(*) from public.requisicoes where veiculo_id = %s", c.veiculo)
            == 0
        )
        assert c.total(c.criar()) == 1


@pytest.mark.parametrize(
    "rotulo",
    [
        "104 Norte, Alameda 2, Lote 10",
        "CEP 77006-020, Palmas",
        "x" * 200,
        "2° andar",
        "Quadra 104 Sul, Av. JK, 1500",
        "km 12,5 da TO-050",
        "km 12,5 a km 18,75 da TO-050",
        "Avenida Teotônio Segurado, 1.500",
        "Bloco B, 2º andar, sala 10",
        "Sec.Fazenda/TO, Av.JK/Centro",
    ],
)
def test_rotulos_legitimos_sao_aceitos(rotulo: str) -> None:
    with cena() as c:
        assert c.total(c.criar(p_destino_rotulo=rotulo)) == 1


@pytest.mark.parametrize("valor", ["0", "-10", "-10.1", "-10.184", "-10.184000", "90"])
def test_origem_com_ate_3_casas_e_aceita(valor: str) -> None:
    with cena() as c:
        assert c.total(c.criar(p_origem_latitude=valor, p_origem_longitude=valor)) == 1


@pytest.mark.parametrize(
    "valores", ["-10.1841, 0", "-10.184001, 0", "0, -48.3331", "0, -48.333001"]
)
def test_origem_com_mais_de_3_casas_recusada_pelo_check(valores: str) -> None:
    """Direto na tabela (com o marcador), para ver o nome do CHECK que a RPC troca por 22023."""
    with cena() as c:
        rid = h.inserir_requisicao(c.conn, c.sol, c.veiculo)
        c.conn.execute("select set_config('sisveiculos.registro_trajeto', %s, true)", (str(rid),))
        assert "'A', 0, 0," in INSERT_DIRETO
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            with c.conn.transaction():
                c.conn.execute(INSERT_DIRETO.replace("'A', 0, 0,", f"'A', {valores},"), (rid,))
        assert exc.value.diag.constraint_name == "ck_requisicoes_trajetos_origem_aproximada"


def test_veiculo_ocupado_recusa_pelo_indice() -> None:
    with cena() as c:
        c.criar()
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            with c.conn.transaction():
                c.criar()
        assert exc.value.diag.constraint_name == INDICE


def test_usuario_inativo_segue_recusado_pelos_gatilhos() -> None:
    inativo = h.criar_usuario("trj-inativo", ativo=False)
    with cena() as c:
        with pytest.raises(psycopg.Error) as exc:
            with c.conn.transaction():
                c.criar(p_usuario_id=inativo)
        assert h.sqlstate(exc) == "AG002"


def test_concorrencia_duas_rpcs_no_mesmo_veiculo_so_uma_persiste(flag_gravada: uuid.UUID) -> None:
    veiculo = h.novo_veiculo(flag_gravada)
    usuarios = [h.criar_usuario("trj-conc"), h.criar_usuario("trj-conc")]
    barreira = threading.Barrier(2)
    trava = threading.Lock()
    resultados: list[str] = []

    def tentar(usuario: uuid.UUID) -> None:
        with psycopg.connect(h.DSN) as conn:
            barreira.wait(timeout=60)
            try:
                chamar(conn, **dados(usuario, veiculo))
                conn.commit()
                r = "ok"
            except psycopg.errors.UniqueViolation as e:
                conn.rollback()
                r = f"conflito:{e.diag.constraint_name}"
        with trava:
            resultados.append(r)

    threads = [threading.Thread(target=tentar, args=(u,)) for u in usuarios]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=90)
    assert sorted(resultados) == [f"conflito:{INDICE}", "ok"]
    with h.conectar() as c:
        assert (
            _um(
                c,
                "select count(*) from public.requisicoes r join public.requisicoes_trajetos t on t.requisicao_id = r.id "
                "where r.veiculo_id = %s",
                veiculo,
            )
            == 1
        )
        assert _um(c, "select count(*) from public.requisicoes where veiculo_id = %s", veiculo) == 1


# --- append-only ----------------------------------------------------------------------------------------
INSERT_DIRETO = (
    f"insert into {TABELA} (requisicao_id, origem_rotulo, origem_latitude, origem_longitude, destino_rotulo, "
    "destino_latitude, destino_longitude, distancia_m, duracao_s, geometria, provedor) "
    "values (%s, 'A', 0, 0, 'B', 0, 0, 1, 1, 'abcd', 'openrouteservice')"
)


def test_update_delete_truncate_recusados_ate_para_o_dono() -> None:
    with cena() as c:
        rid = c.criar()
        assert (
            c.recusa(f"update {TABELA} set distancia_m = 1 where requisicao_id = %s", rid)
            == "AG003"
        )
        assert c.recusa(f"delete from {TABELA} where requisicao_id = %s", rid) == "AG003"
        assert c.recusa(f"truncate {TABELA}") == "AG003"
        assert c.total(rid) == 1


def test_insert_direto_sem_marcador_recusado() -> None:
    with cena() as c:
        rid = h.inserir_requisicao(c.conn, c.sol, c.veiculo)
        assert c.recusa(INSERT_DIRETO, rid) == "AG003"


def test_marcador_com_flag_desligada_recusa_ag047() -> None:
    with cena(ligado=False) as c:
        rid = h.inserir_requisicao(c.conn, c.sol, c.veiculo)
        c.conn.execute("select set_config('sisveiculos.registro_trajeto', %s, true)", (str(rid),))
        assert c.recusa(INSERT_DIRETO, rid) == "AG047"


def test_desligar_a_flag_nao_apaga_dados() -> None:
    with cena() as c:
        rid = c.criar()
        _flag(c.conn, False, c.admin)
        assert c.total(rid) == 1


# --- auditoria ------------------------------------------------------------------------------------------
def test_auditoria_uma_linha_sem_coordenadas_nem_rotulos() -> None:
    with cena() as c:
        rid = c.criar()
        linhas = c.conn.execute(
            "select acao, ator_id, de, para, detalhes from public.auditoria "
            "where tabela = 'requisicoes' and registro_id = %s order by id",
            (rid,),
        ).fetchall()
        assert [linha[0] for linha in linhas] == ["criada", "trajeto_mapa_registrado"]
        assert linhas[1][1:] == (c.sol, None, None, {"recurso": "trajeto_mapa"})
        texto = json.dumps([str(linha) for linha in linhas], ensure_ascii=False)
        for proibido in (LAT_O, LON_O, LAT_D, LON_D, GEOMETRIA, "Rua A", "Avenida B"):
            assert proibido not in texto


def test_backend_nao_forja_as_acoes_novas() -> None:
    for acao in ("trajeto_mapa_registrado", "trajeto_mapa_expurgado"):
        with pytest.raises(psycopg.Error) as exc:
            with h.conectar() as c:
                c.execute(
                    "select public.registrar_auditoria('requisicoes', null, %s, null)", (acao,)
                )
        assert h.sqlstate(exc) == "AG003"


# --- expurgo --------------------------------------------------------------------------------------------
def test_expurgo_apaga_so_vencidos_mantem_requisicao_e_audita() -> None:
    with cena() as c:
        velho = c.criar()
        novo = c.criar(p_veiculo_id=c.outro_veiculo)
        c.envelhecer(velho, "12 months 1 day")
        c.envelhecer(novo, "11 months")
        c.conn.execute("set local role service_role")
        n = _um(c.conn, "select public.expurgar_trajetos_vencidos()")
        c.conn.execute("reset role")
        assert isinstance(n, int) and n >= 1
        assert (c.total(velho), c.total(novo)) == (0, 1)
        assert _um(c.conn, "select count(*) from public.requisicoes where id = %s", velho) == 1
        linha = c.conn.execute(
            "select tabela, registro_id, ator_id, detalhes from public.auditoria "
            "where acao = 'trajeto_mapa_expurgado' order by id desc limit 1"
        ).fetchone()
        assert linha is not None and linha[:3] == ("requisicoes", None, None)
        assert set(linha[3]) == {"recurso", "apagadas", "corte"} and linha[3]["apagadas"] == n
        assert _um(c.conn, "select current_setting('sisveiculos.expurgo_trajetos', true)") in (
            "",
            None,
        )
        # o marcador foi desligado: o DELETE direto volta a ser recusado
        assert c.recusa(f"delete from {TABELA} where requisicao_id = %s", novo) == "AG003"


def test_marcador_nao_libera_linha_recente_nem_update() -> None:
    with cena() as c:
        rid = c.criar()
        c.envelhecer(rid, "11 months")
        c.conn.execute("select set_config('sisveiculos.expurgo_trajetos', '1', true)")
        assert c.recusa(f"delete from {TABELA} where requisicao_id = %s", rid) == "AG003"
        c.envelhecer(rid, "13 months")
        assert (
            c.recusa(f"update {TABELA} set distancia_m = 1 where requisicao_id = %s", rid)
            == "AG003"
        )


def test_delete_direto_de_linha_vencida_sem_marcador_recusado() -> None:
    with cena() as c:
        rid = c.criar()
        c.envelhecer(rid, "13 months")
        assert c.recusa(f"delete from {TABELA} where requisicao_id = %s", rid) == "AG003"


def test_expurgo_sem_vencidos_audita_zero_e_nao_muda_marcador_de_requisicoes() -> None:
    with cena() as c:
        sql = "select public.atualizacoes_versao(%s) ->> 'requisicoes'"
        antes = _um(c.conn, sql, c.admin)
        c.conn.execute("select public.expurgar_trajetos_vencidos()")
        assert _um(c.conn, sql, c.admin) == antes
        detalhes = _um(
            c.conn,
            "select detalhes from public.auditoria where acao = 'trajeto_mapa_expurgado' order by id desc limit 1",
        )
        assert isinstance(detalhes, dict) and isinstance(detalhes["apagadas"], int)


def test_cron_mensal_se_houver_pg_cron() -> None:
    with h.conectar() as c:
        if not c.execute("select 1 from pg_extension where extname = 'pg_cron'").fetchone():
            pytest.skip("pg_cron indisponivel neste banco: a migration so avisa")
        jobs = c.execute(
            "select schedule, command from cron.job where jobname = 'expurgar-trajetos'"
        ).fetchall()
    assert jobs == [("33 3 1 * *", "select public.expurgar_trajetos_vencidos()")]


# --- exportacao/importacao ------------------------------------------------------------------------------
def test_exportacao_nao_inclui_a_tabela_e_importacao_segue_funcionando(
    flag_gravada: uuid.UUID,
) -> None:
    """A FK nova nao pode quebrar exportar/importar; a tabela fica fora do arquivo."""
    sol, veiculo = h.criar_usuario("trj-imp"), h.novo_veiculo(flag_gravada)
    nova = str(uuid.uuid4())
    with h.conectar() as c:
        linha = chamar(c, **dados(sol, veiculo))
        rid = linha["id"]
        c.execute(
            "update public.requisicoes set status = 'cancelada', cancelada_por = %s where id = %s",
            (sol, rid),
        )
        ex = _um(c, "select public.exportar_dados(%s)", flag_gravada)
        assert isinstance(ex, dict) and "requisicoes_trajetos" not in ex["tabelas"]
        texto = json.dumps(ex, ensure_ascii=False)
        assert LAT_O not in texto and LON_D not in texto
        existente = next(r for r in ex["tabelas"]["requisicoes"] if r["id"] == rid)
        arquivo = {"versao": 1, "tabelas": {"requisicoes": [existente, {**existente, "id": nova}]}}
        sql = "select public.importar_dados(%s::jsonb, %s, %s)"
        for confirmar in (False, True):
            res = _um(c, sql, json.dumps(arquivo), flag_gravada, confirmar)
            assert isinstance(res, dict) and res["erros"] == [], res
            assert res["resumo"]["requisicoes"] == {"novos": 1, "existentes": 1, "conflitos": 0}
        assert _um(c, f"select count(*) from {TABELA} where requisicao_id = %s", rid) == 1
        assert _um(c, f"select count(*) from {TABELA} where requisicao_id = %s", nova) == 0


def test_importar_a_tabela_nova_e_recusado_ag060() -> None:
    admin = h.admin_ativo_qualquer() or h.criar_usuario("trj-admin", "admin")
    arquivo = json.dumps({"versao": 1, "tabelas": {"requisicoes_trajetos": []}})
    with pytest.raises(psycopg.Error) as exc:
        with h.conectar() as c:
            c.execute("select public.importar_dados(%s::jsonb, %s, false)", (arquivo, admin))
    assert h.sqlstate(exc) == "AG060"


# --- migrations -----------------------------------------------------------------------------------------
_DEF_ACAO = (
    "select pg_get_constraintdef(oid) from pg_constraint "
    "where conrelid = 'public.auditoria'::regclass and conname = 'ck_auditoria_acao'"
)
# Acoes criadas por migrations posteriores a 20261211120000: saem antes de reaplica-la.
_ACOES_POSTERIORES = (
    "viagem_avaliada", "avaliacao_expurgada", "mensagem_ocultada", "mensagem_expurgada",
)  # fmt: skip


@pytest.mark.parametrize(
    ("de", "para", "aceita"),
    [
        (", 'trajeto_mapa_registrado'::text, 'trajeto_mapa_expurgado'::text", "", True),  # 33
        (", 'trajeto_mapa_expurgado'::text", "", False),  # 34
        ("'criada'::text", "'criada'::text, 'zz_extra'::text", False),  # 36 com uma desconhecida
        (", 'trajeto_mapa_registrado'::text", ", 'zz_extra'::text", False),  # 35 sem as duas novas
    ],
)
def test_migration_confere_a_quantidade_de_acoes(de: str, para: str, aceita: bool) -> None:
    with h.reaplicando_migration() as c:
        h.retroceder_ck_auditoria(c, _ACOES_POSTERIORES)
        atual = str(_um(c, _DEF_ACAO))
        assert atual.count(de) == 1
        c.execute("alter table public.auditoria drop constraint ck_auditoria_acao")
        # NOT VALID: linhas ja gravadas com as acoes novas nao importam aqui.
        c.execute(
            f"alter table public.auditoria add constraint ck_auditoria_acao {atual.replace(de, para)} not valid"  # type: ignore[arg-type]
        )
        if aceita:
            c.execute(MIGRATIONS[0])  # type: ignore[arg-type]
            assert len(re.findall("'[^']*'", str(_um(c, _DEF_ACAO)))) == 35
            return
        with pytest.raises(psycopg.Error) as exc:
            with c.transaction():
                c.execute(MIGRATIONS[0])  # type: ignore[arg-type]
        assert "lista inesperada" in str(exc.value.diag.message_primary)


def test_migrations_idempotentes() -> None:
    with h.reaplicando_migration() as c:
        h.retroceder_ck_auditoria(c, _ACOES_POSTERIORES)
        for _ in range(2):
            for sql in MIGRATIONS:
                c.execute(sql)  # type: ignore[arg-type]
        acoes = _um(
            c,
            "select pg_get_constraintdef(oid) from pg_constraint "
            "where conrelid = 'public.auditoria'::regclass and conname = 'ck_auditoria_acao'",
        )
    for acao in (
        "trajeto_mapa_registrado",
        "trajeto_mapa_expurgado",
        "perfil_telefone_alterado",
        "criada",
    ):
        assert f"'{acao}'" in str(acoes)
