"""Limpeza do Storage (app/ops/limpar_storage.py) com Storage e banco falsos."""

from __future__ import annotations

import io
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from app.ops import limpar_storage as ls

URL = "https://abcdefghijklmnopqrst.supabase.co"
REF = "abcdefghijklmnopqrst"
FRASE = f"APAGAR ARQUIVOS {REF}"
SEGREDO = "chave-service-role-super-secreta"

ADMIN = "11111111-1111-1111-1111-111111111111"
USUARIO = "22222222-2222-2222-2222-222222222222"
FOTO_ADMIN = f"{ADMIN}/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa.jpg"
FOTO_USUARIO = f"{USUARIO}/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb.png"
ORFA = f"{USUARIO}/cccccccc-cccc-cccc-cccc-cccccccccccc.webp"
STAGING = f"tmp/{ADMIN}/dddddddd-dddd-dddd-dddd-dddddddddddd"
# Foto já trocada: tem linha em perfil_fotos (removida_em preenchido), mas não é a vigente.
TROCADA = f"{ADMIN}/eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee.jpg"

AGORA = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
DATA_ANTIGA = "2026-11-01T10:00:00.000Z"
DATA_RECENTE = "2026-11-23T11:50:00+00:00"  # 10 min antes de AGORA


class StorageFalso:
    """Simula a listagem do Storage: por pasta, itens com `id` nulo para subpastas."""

    def __init__(self, buckets: dict[str, list[str]]) -> None:
        self.arquivos = {b: set(c) for b, c in buckets.items()}
        self.chamadas_listar: list[tuple[str, str, int, int]] = []
        self.remocoes: list[tuple[str, list[str]]] = []
        self.falhar_remocao = False
        # caminho -> created_at (ISO); sem entrada usa DATA_ANTIGA. None = Storage sem data.
        self.datas: dict[str, str | None] = {}
        self.ignorar_remocao: set[str] = set()  # simula remoção que não pegou
        self.ao_remover: list[tuple[str, str]] = []  # (bucket, caminho) criados na 1ª remoção

    def listar_buckets(self) -> list[str]:
        return list(self.arquivos)

    def listar(self, bucket: str, prefixo: str, limite: int, offset: int) -> list[dict[str, Any]]:
        self.chamadas_listar.append((bucket, prefixo, limite, offset))
        base = f"{prefixo}/" if prefixo else ""
        itens: dict[str, dict[str, Any]] = {}
        for c in self.arquivos[bucket]:
            if not c.startswith(base):
                continue
            resto = c[len(base) :]
            nome, _, sub = resto.partition("/")
            if sub:
                itens[nome] = {"name": nome, "id": None}
            else:
                data = self.datas.get(c, DATA_ANTIGA)
                itens[nome] = {"name": nome, "id": "x", "created_at": data, "updated_at": data}
        ordenados = [itens[k] for k in sorted(itens)]
        return ordenados[offset : offset + limite]

    def remover(self, bucket: str, caminhos: list[str]) -> None:
        if self.falhar_remocao:
            raise RuntimeError(f"erro com caminho {caminhos[0]} e https://x/sign?token=abc")
        assert len(caminhos) <= ls.TAMANHO_LOTE_REMOCAO
        self.remocoes.append((bucket, list(caminhos)))
        self.arquivos[bucket] -= set(caminhos) - self.ignorar_remocao
        for b, c in self.ao_remover:
            self.arquivos[b].add(c)
        self.ao_remover = []


class BancoFalso:
    def __init__(
        self,
        *,
        lacrado: bool | Exception = False,
        fotos: dict[str, bool] | None = None,
        admins: set[str] | None = None,
        nao_admin: int | Exception = 0,
        checklist_fotos: int | Exception = 0,
        requisicoes: int = 0,
    ) -> None:
        self.lacrado = lacrado
        self.nao_admin = nao_admin
        self.checklist_fotos = checklist_fotos
        self.requisicoes = requisicoes
        # caminho -> vigente (removida_em IS NULL); False = linha de foto trocada/removida
        self.fotos = (
            fotos if fotos is not None else {FOTO_ADMIN: True, FOTO_USUARIO: True, TROCADA: False}
        )
        self.admins = admins if admins is not None else {ADMIN}

    def banco_lacrado(self) -> bool:
        if isinstance(self.lacrado, Exception):
            raise self.lacrado
        return self.lacrado

    def caminhos_fotos_vigentes(self) -> set[str]:
        return {c for c, vigente in self.fotos.items() if vigente}

    def admins_ativos(self) -> set[str]:
        return set(self.admins)

    def contagem_perfis_nao_admin(self) -> int:
        if isinstance(self.nao_admin, Exception):
            raise self.nao_admin
        return self.nao_admin

    def contagem_checklist_fotos(self) -> int:
        if isinstance(self.checklist_fotos, Exception):
            raise self.checklist_fotos
        return self.checklist_fotos

    def contagem_requisicoes(self) -> int:
        return self.requisicoes


def _storage() -> StorageFalso:
    return StorageFalso(
        {
            "checklists": [
                "r1/saida/f1.jpg",
                "r1/chegada/f2.png",
                "r2/saida/f3.webp",
                f"r2/saida/{ls.PLACEHOLDER_PASTA}",
            ],
            "avatares": [FOTO_ADMIN, FOTO_USUARIO, ORFA, STAGING, TROCADA],
            "outro": ["qualquer/coisa.txt"],
        }
    )


def _rodar(
    argv: list[str],
    storage: StorageFalso,
    banco: BancoFalso | None = None,
    entrada: str = "",
    ao_pedir_frase: Callable[[], None] | None = None,
) -> tuple[int, str]:
    saida = io.StringIO()

    def ler() -> str:
        if ao_pedir_frase:
            ao_pedir_frase()
        return entrada

    codigo = ls.rodar(
        argv,
        cliente=storage,
        banco=banco or BancoFalso(),
        supabase_url=URL,
        entrada=ler,
        saida=saida,
        agora=lambda: AGORA,
    )
    return codigo, saida.getvalue()


def _apagados(storage: StorageFalso, bucket: str) -> set[str]:
    return {c for b, lote in storage.remocoes if b == bucket for c in lote}


# ----------------------------------------------------------------------------- regras puras


def test_ref_do_projeto() -> None:
    assert ls.ref_do_projeto(URL) == REF
    assert ls.ref_do_projeto("http://127.0.0.1:54321") == "127.0.0.1"
    with pytest.raises(ls.Recusado):
        ls.ref_do_projeto("")


def test_dono_do_caminho() -> None:
    assert ls.dono_do_caminho(FOTO_USUARIO) == USUARIO
    assert ls.dono_do_caminho(STAGING) == ADMIN
    assert ls.dono_do_caminho("solto.jpg") is None
    assert ls.dono_do_caminho("tmp/x") is None


def test_paginacao_lista_todos_os_arquivos() -> None:
    nomes = [f"r/saida/{i:04d}.jpg" for i in range(ls.TAMANHO_PAGINA * 2 + 7)]
    storage = StorageFalso({"checklists": nomes})
    assert sorted(ls.listar_arquivos(storage, "checklists")) == sorted(nomes)
    offsets = [o for _, p, _, o in storage.chamadas_listar if p == "r/saida"]
    assert offsets == [0, ls.TAMANHO_PAGINA, ls.TAMANHO_PAGINA * 2]


def test_remocao_em_lotes() -> None:
    nomes = [f"r/saida/{i:04d}.jpg" for i in range(ls.TAMANHO_LOTE_REMOCAO * 2 + 1)]
    storage = StorageFalso({"checklists": nomes})
    codigo, _ = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK
    assert len(storage.remocoes) == 3
    assert storage.arquivos["checklists"] == set()


# ----------------------------------------------------------------------------- ensaio e frase


def test_ensaio_nao_apaga_e_mostra_contagens() -> None:
    storage = _storage()
    codigo, out = _rodar([], storage)
    assert codigo == ls.SAIDA_OK
    assert storage.remocoes == []
    assert "ENSAIO" in out
    assert "checklists: 3 arquivo(s); apagar 3; manter 0" in out
    assert "avatares: 5 arquivo(s); apagar 3; manter 2" in out
    assert "outro: 1 arquivo(s); bucket fora da limpeza" in out
    assert FRASE in out


def test_frase_errada_recusa() -> None:
    storage = _storage()
    codigo, out = _rodar(["--executar", "--confirmacao", "APAGAR ARQUIVOS outro"], storage)
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []
    assert "RECUSADO" in out


def test_frase_vazia_no_stdin_recusa() -> None:
    storage = _storage()
    codigo, _ = _rodar(["--executar"], storage, entrada="")
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []


def test_frase_pelo_stdin_executa() -> None:
    storage = _storage()
    codigo, _ = _rodar(["--executar"], storage, entrada=FRASE + "\n")
    assert codigo == ls.SAIDA_OK
    assert storage.remocoes


# ----------------------------------------------------------------------------- modos


def test_manter_usuarios_fica_so_a_foto_vigente_de_cada_perfil() -> None:
    storage = _storage()
    codigo, out = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK, out
    assert storage.arquivos["checklists"] == {f"r2/saida/{ls.PLACEHOLDER_PASTA}"}
    assert _apagados(storage, "avatares") == {ORFA, STAGING, TROCADA}
    assert storage.arquivos["avatares"] == {FOTO_ADMIN, FOTO_USUARIO}
    assert "CONCLUÍDO" in out


def test_apagar_usuarios_mantem_so_fotos_de_admin_ativo() -> None:
    storage = _storage()
    codigo, _ = _rodar(["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK
    assert storage.arquivos["avatares"] == {FOTO_ADMIN}
    assert _apagados(storage, "avatares") == {FOTO_USUARIO, ORFA, STAGING, TROCADA}


def test_apagar_usuarios_foto_do_admin_nao_vigente_e_apagada() -> None:
    storage = _storage()
    banco = BancoFalso(fotos={FOTO_USUARIO: True, FOTO_ADMIN: False})
    codigo, _ = _rodar(["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage, banco)
    assert codigo == ls.SAIDA_OK
    assert storage.arquivos["avatares"] == set()


def test_outro_bucket_intocado() -> None:
    storage = _storage()
    _rodar(["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage)
    assert storage.arquivos["outro"] == {"qualquer/coisa.txt"}
    assert all(b != "outro" for b, _ in storage.remocoes)


def test_executar_plano_ignora_bucket_nao_gerenciado() -> None:
    storage = _storage()
    plano = ls.PlanoBucket("outro", 1, ["qualquer/coisa.txt"], gerenciado=False)
    ls.executar_plano(storage, [plano])
    assert storage.remocoes == []


# ----------------------------------------------------------------------------- lacre


def test_lacrado_recusa_ensaio_e_execucao() -> None:
    for argv in ([], ["--executar", "--confirmacao", FRASE]):
        storage = _storage()
        codigo, out = _rodar(argv, storage, BancoFalso(lacrado=True))
        assert codigo == ls.SAIDA_RECUSADO
        assert "LACRADO" in out
        assert storage.remocoes == []


def test_lacre_desconhecido_avisa_no_ensaio_e_recusa_execucao() -> None:
    storage = _storage()
    codigo, out = _rodar([], storage, BancoFalso(lacrado=RuntimeError(SEGREDO)))
    assert codigo == ls.SAIDA_OK
    assert "AVISO" in out
    assert SEGREDO not in out

    codigo, out = _rodar(
        ["--executar", "--confirmacao", FRASE], storage, BancoFalso(lacrado=RuntimeError("x"))
    )
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []


# ----------------------------------------------------------------------------- saída segura


def test_saida_sem_segredos_urls_ou_caminhos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", SEGREDO)
    storage = _storage()
    textos = [
        _rodar([], storage)[1],
        _rodar(["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage)[1],
    ]
    falha = _storage()
    falha.falhar_remocao = True
    codigo, out_falha = _rodar(["--executar", "--confirmacao", FRASE], falha)
    assert codigo == ls.SAIDA_FALHA
    textos.append(out_falha)
    for out in textos:
        assert SEGREDO not in out
        assert "http" not in out
        assert "token" not in out
        for proibido in (ADMIN, USUARIO, "r1/", "tmp/", "qualquer/coisa"):
            assert proibido not in out


def test_adaptador_real_le_lacre_e_pagina_banco() -> None:
    class Resp:
        def __init__(self, data: Any) -> None:
            self.data = data

        def execute(self) -> Resp:
            return self

    class Consulta:
        def __init__(self, linhas: list[dict[str, Any]], filtros: list[Any]) -> None:
            self.linhas, self.filtros = linhas, filtros

        def select(self, *_: Any) -> Consulta:
            return self

        def eq(self, coluna: str, valor: Any) -> Consulta:
            self.filtros.append((coluna, valor))
            return self

        def is_(self, coluna: str, valor: Any) -> Consulta:
            self.filtros.append(("is", coluna, valor))
            return self

        def order(self, *_: Any) -> Consulta:
            return self

        def range(self, a: int, b: int) -> Resp:
            return Resp(self.linhas[a : b + 1])

    filtros: list[Any] = []
    linhas = [{"caminho": f"u/{i}.jpg"} for i in range(ls.TAMANHO_PAGINA_BANCO + 5)]

    class Cliente:
        def rpc(self, nome: str) -> Resp:
            assert nome == ls.RPC_LACRE
            return Resp(True)

        def table(self, nome: str) -> Consulta:
            if nome == "perfil_fotos":
                return Consulta(linhas, filtros)
            return Consulta([{"id": ADMIN}], filtros)

    fonte = ls.SupabaseFonteBanco(Cliente())
    assert fonte.banco_lacrado() is True
    assert len(fonte.caminhos_fotos_vigentes()) == ls.TAMANHO_PAGINA_BANCO + 5
    assert ("is", "removida_em", "null") in filtros
    assert fonte.admins_ativos() == {ADMIN}
    assert ("role", "admin") in filtros and ("ativo", True) in filtros

    class ClienteRuim(Cliente):
        def rpc(self, nome: str) -> Resp:
            return Resp(None)

    with pytest.raises(ls.LacreDesconhecido):
        ls.SupabaseFonteBanco(ClienteRuim()).banco_lacrado()


# ----------------------------------------------------------------------------- A-1: modo B


def test_modo_b_recusa_se_ha_perfil_que_nao_e_admin_ativo() -> None:
    storage = _storage()
    banco = BancoFalso(nao_admin=3)
    codigo, out = _rodar(
        ["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage, banco
    )
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []
    assert "3 conta(s) que não são admin ativo" in out
    assert USUARIO not in out and ADMIN not in out


def test_modo_b_recusa_sem_admin_ativo() -> None:
    storage = _storage()
    banco = BancoFalso(admins=set())
    codigo, out = _rodar(
        ["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage, banco
    )
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []
    assert "nenhum admin ativo" in out


def test_modo_a_nao_exige_so_admins() -> None:
    storage = _storage()
    codigo, _ = _rodar(["--executar", "--confirmacao", FRASE], storage, BancoFalso(nao_admin=5))
    assert codigo == ls.SAIDA_OK


def test_modo_b_ensaio_avisa_e_nao_recusa() -> None:
    storage = _storage()
    codigo, out = _rodar(["--apagar-usuarios"], storage, BancoFalso(nao_admin=2, admins=set()))
    assert codigo == ls.SAIDA_OK
    assert storage.remocoes == []
    assert "AVISO (a execução seria recusada)" in out
    assert "nenhum admin ativo" in out and "2 conta(s)" in out


def test_modo_b_falha_ao_contar_perfis_recusa() -> None:
    storage = _storage()
    banco = BancoFalso(nao_admin=RuntimeError(SEGREDO))
    codigo, out = _rodar(
        ["--executar", "--apagar-usuarios", "--confirmacao", FRASE], storage, banco
    )
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []
    assert SEGREDO not in out


# ----------------------------------------------------------------------------- A-2: SQL→Storage


@pytest.mark.parametrize("contagens", [{"checklist_fotos": 4}, {"requisicoes": 1}])
def test_execucao_recusa_se_banco_nao_foi_limpo(contagens: dict[str, int]) -> None:
    storage = _storage()
    codigo, out = _rodar(["--executar", "--confirmacao", FRASE], storage, BancoFalso(**contagens))
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []
    assert "rode antes o SQL de limpeza" in out


def test_ensaio_avisa_se_banco_nao_foi_limpo() -> None:
    storage = _storage()
    codigo, out = _rodar([], storage, BancoFalso(checklist_fotos=2, requisicoes=1))
    assert codigo == ls.SAIDA_OK
    assert "AVISO (a execução seria recusada)" in out
    assert "1 requisição(ões) e 2 foto(s)" in out


def test_falha_ao_contar_checklist_recusa_execucao() -> None:
    storage = _storage()
    banco = BancoFalso(checklist_fotos=RuntimeError("x"))
    codigo, _ = _rodar(["--executar", "--confirmacao", FRASE], storage, banco)
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []


def test_banco_sujo_depois_da_frase_recusa() -> None:
    storage = _storage()
    banco = BancoFalso()

    def criar_requisicao() -> None:
        banco.requisicoes = 1

    codigo, _ = _rodar(
        ["--executar"], storage, banco, entrada=FRASE, ao_pedir_frase=criar_requisicao
    )
    assert codigo == ls.SAIDA_RECUSADO
    assert storage.remocoes == []


# ----------------------------------------------------------------------------- M-1: plano velho


def test_foto_que_vira_vigente_depois_do_plano_fica() -> None:
    storage = _storage()
    banco = BancoFalso()

    def registrar_orfa() -> None:
        banco.fotos[ORFA] = True

    codigo, out = _rodar(
        ["--executar"], storage, banco, entrada=FRASE, ao_pedir_frase=registrar_orfa
    )
    assert codigo == ls.SAIDA_OK, out
    assert ORFA in storage.arquivos["avatares"]
    assert ORFA not in _apagados(storage, "avatares")
    assert "1 arquivo(s) viraram foto vigente" in out


def test_admin_promovido_depois_do_plano_mantem_foto_no_modo_b() -> None:
    storage = _storage()
    banco = BancoFalso()

    def promover() -> None:
        banco.admins.add(USUARIO)

    codigo, _ = _rodar(
        ["--executar", "--apagar-usuarios"],
        storage,
        banco,
        entrada=FRASE,
        ao_pedir_frase=promover,
    )
    assert codigo == ls.SAIDA_OK
    assert FOTO_USUARIO in storage.arquivos["avatares"]


def test_staging_recente_ou_sem_data_nao_e_apagado() -> None:
    storage = _storage()
    sem_data = f"tmp/{USUARIO}/ffffffff-ffff-ffff-ffff-ffffffffffff"
    storage.arquivos["avatares"].add(sem_data)
    storage.datas[STAGING] = DATA_RECENTE
    storage.datas[sem_data] = None
    codigo, out = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK, out
    assert {STAGING, sem_data} <= storage.arquivos["avatares"]
    assert _apagados(storage, "avatares") == {ORFA, TROCADA}


def test_staging_antigo_e_apagado() -> None:
    storage = _storage()
    storage.datas[STAGING] = "2026-11-23T10:59:00Z"  # 61 min antes de AGORA
    codigo, _ = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK
    assert STAGING in _apagados(storage, "avatares")


# ----------------------------------------------------------------------------- M-2: conferência


def test_arquivo_novo_durante_a_remocao_nao_gera_falha() -> None:
    storage = _storage()
    storage.ao_remover = [("checklists", "r9/saida/novo.jpg"), ("avatares", ORFA + ".novo")]
    codigo, out = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_OK, out
    assert "INFO: 2 arquivo(s) surgiram durante a limpeza" in out
    assert "ATENÇÃO" not in out
    assert "r9/" not in out and USUARIO not in out
    assert "r9/saida/novo.jpg" in storage.arquivos["checklists"]


def test_arquivo_do_plano_que_ficou_gera_falha() -> None:
    storage = _storage()
    storage.ignorar_remocao = {"r1/saida/f1.jpg"}
    codigo, out = _rodar(["--executar", "--confirmacao", FRASE], storage)
    assert codigo == ls.SAIDA_FALHA
    assert "ATENÇÃO: 1 arquivo(s) do plano não foram apagados" in out
    assert "r1/" not in out


# ----------------------------------------------------------------------------- adaptador: contagens


def test_adaptador_real_conta_e_falha_fechado() -> None:
    class Resp:
        def __init__(self, count: Any) -> None:
            self.count = count

    class Consulta:
        def __init__(self, tabela: str, contagens: dict[Any, Any]) -> None:
            self.tabela, self.contagens, self.filtros = tabela, contagens, []
            self.opcoes: dict[str, Any] = {}

        def select(self, *_: Any, **kw: Any) -> Consulta:
            self.opcoes = kw
            return self

        def eq(self, coluna: str, valor: Any) -> Consulta:
            self.filtros.append((coluna, valor))
            return self

        def limit(self, _: int) -> Consulta:
            return self

        def execute(self) -> Resp:
            assert self.opcoes.get("count") == "exact"
            return Resp(self.contagens[(self.tabela, tuple(self.filtros))])

    contagens: dict[Any, Any] = {
        ("perfis", ()): 5,
        ("perfis", (("role", "admin"), ("ativo", True))): 2,
        ("checklist_fotos", ()): 7,
        ("requisicoes", ()): 0,
    }

    class Cliente:
        def table(self, nome: str) -> Consulta:
            return Consulta(nome, contagens)

    fonte = ls.SupabaseFonteBanco(Cliente())
    assert fonte.contagem_perfis_nao_admin() == 3
    assert fonte.contagem_checklist_fotos() == 7
    assert fonte.contagem_requisicoes() == 0

    contagens[("requisicoes", ())] = None
    with pytest.raises(RuntimeError):
        fonte.contagem_requisicoes()
