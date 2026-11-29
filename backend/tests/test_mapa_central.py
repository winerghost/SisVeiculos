"""Proteções do mapa: cache, teto diário, vagas, prazo total e disjuntor (sem rede)."""

from __future__ import annotations

import logging
import threading
from datetime import date
from typing import Any

import pytest

from app.mapa.central import (
    CIRCUITO_ABERTURA_S,
    CIRCUITO_FALHAS,
    MAX_CACHE,
    MOTIVOS_TEXTO_LIVRE,
    TTL_CACHE_S,
    CentralMapa,
    ConsultaEmCurso,
    ConsultaRecusada,
    MapaIndisponivel,
    MapaOcupado,
    RotaNaoEncontrada,
)
from app.mapa.provedores import ErroProvedorMapa, Ponto
from tests.fakes_mapa import ProvedorMapaFalso

A, B = Ponto(-10.18412, -48.33371), Ponto(-10.24915, -48.32428)


class Relogio:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def prov() -> ProvedorMapaFalso:
    return ProvedorMapaFalso()


# ------------------------------------------------------------------ sem provedor
def test_sem_provedor_503() -> None:
    central = CentralMapa(None)
    assert central.configurado is False
    with pytest.raises(MapaIndisponivel) as e:
        central.buscar("forum", 5)
    assert e.value.status == 503


# ------------------------------------------------------------------ cache
def test_cache_com_ttl(prov: ProvedorMapaFalso) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel)
    for _ in range(3):
        assert central.rota(A, B) == prov.resposta_rota
        central.buscar("Forum", 5)
        central.buscar("FORUM", 5)
        central.reverter(A)
    assert [c[0] for c in prov.chamadas] == ["rota", "buscar", "reverter"]
    rel.t += TTL_CACHE_S + 1
    central.rota(A, B)
    assert len(prov.chamadas) == 4


def test_cache_por_coordenada_arredondada_e_provedor_recebe_o_arredondado(
    prov: ProvedorMapaFalso,
) -> None:
    central = CentralMapa(prov)
    central.rota(Ponto(-10.184121, -48.33371), B)
    central.rota(Ponto(-10.184119, -48.33371), B)  # igual a 5 casas
    central.rota(Ponto(-10.18413, -48.33371), B)  # difere na 5ª casa
    assert [c[1].latitude for c in prov.chamadas] == [-10.18412, -10.18413]
    prov.chamadas.clear()
    central.reverter(Ponto(-10.184121, -48.33371))
    central.reverter(Ponto(-10.18408, -48.33369))  # igual a 4 casas
    assert [c[1] for c in prov.chamadas] == [Ponto(-10.1841, -48.3337)]


def test_cache_limitado_e_erro_nao_entra(prov: ProvedorMapaFalso) -> None:
    central = CentralMapa(prov)
    prov.erro = ErroProvedorMapa("http")
    with pytest.raises(MapaIndisponivel):
        central.buscar("forum", 5)
    prov.erro = None
    assert central.buscar("forum", 5) == prov.lugares
    for i in range(MAX_CACHE + 20):
        central.buscar(f"forum {i}", 5)
    assert len(central._caches["buscar"]) == MAX_CACHE


def test_reverso_vazio_tambem_e_guardado(prov: ProvedorMapaFalso) -> None:
    prov.endereco = None
    central = CentralMapa(prov)
    assert central.reverter(A) is None and central.reverter(A) is None
    assert len(prov.chamadas) == 1


# ------------------------------------------------------------------ teto diário
def test_teto_diario_por_tipo_e_virada_do_dia(prov: ProvedorMapaFalso) -> None:
    dias = [date(2026, 11, 28)]
    central = CentralMapa(prov, tetos={"buscar": 2, "reverter": 9, "rota": 9}, hoje=lambda: dias[0])
    central.buscar("um", 5)
    central.buscar("dois", 5)
    with pytest.raises(MapaIndisponivel):
        central.buscar("tres", 5)
    central.buscar("um", 5)  # do cache: não gasta cota
    central.reverter(A)  # outro tipo segue
    assert len(prov.chamadas) == 3
    dias[0] = date(2026, 11, 29)
    central.buscar("tres", 5)


def test_teto_exato_sob_concorrencia(prov: ProvedorMapaFalso) -> None:
    central = CentralMapa(prov, tetos={"buscar": 5}, vagas=20)
    resultados: list[bool] = []
    largada = threading.Barrier(20)

    def chamar(i: int) -> None:
        largada.wait()
        try:
            central.buscar(f"termo {i}", 5)
            resultados.append(True)
        except MapaIndisponivel:
            resultados.append(False)

    fios = [threading.Thread(target=chamar, args=(i,)) for i in range(20)]
    for f in fios:
        f.start()
    for f in fios:
        f.join(10)
    assert resultados.count(True) == 5 == len(prov.chamadas) and len(resultados) == 20


# ------------------------------------------------------------------ vagas e prazo total
def test_tres_vagas_com_recusa_imediata(prov: ProvedorMapaFalso) -> None:
    prov.segurar = threading.Event()
    central = CentralMapa(prov)
    fios = [threading.Thread(target=central.buscar, args=(f"termo {i}", 5)) for i in range(3)]
    for f in fios:
        f.start()
    for _ in fios:
        assert prov.entrou.acquire(timeout=5)
    with pytest.raises(MapaOcupado) as e:
        central.rota(A, B)  # a vaga é global, não por tipo
    assert (e.value.status, e.value.codigo) == (503, "mapa_ocupado")
    prov.segurar.set()
    for f in fios:
        f.join(5)
    assert central.rota(A, B) == prov.resposta_rota  # vagas devolvidas


def test_prazo_total_e_vaga_so_volta_no_fim(prov: ProvedorMapaFalso) -> None:
    prov.segurar = threading.Event()
    central = CentralMapa(prov, vagas=1, prazos={"rota": 0.05})
    with pytest.raises(MapaIndisponivel):
        central.rota(A, B)
    with pytest.raises(MapaOcupado):  # a chamada lenta ainda ocupa a vaga
        central.buscar("forum", 5)
    prov.segurar.set()
    assert central._vagas.acquire(timeout=5)
    central._vagas.release()
    assert central.buscar("forum", 5) == prov.lugares


@pytest.mark.parametrize("erro", [ErroProvedorMapa("http"), RuntimeError("ECO"), TimeoutError()])
def test_erro_devolve_a_vaga(prov: ProvedorMapaFalso, erro: Exception) -> None:
    central = CentralMapa(prov, vagas=1)
    prov.erro = erro
    with pytest.raises(MapaIndisponivel):
        central.buscar("forum", 5)
    prov.erro = None
    assert central.buscar("forum", 5) == prov.lugares


# ------------------------------------------------------------------ disjuntor
def test_disjuntor_abre_e_recupera_sem_gastar_cota(prov: ProvedorMapaFalso) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel, tetos={"buscar": CIRCUITO_FALHAS + 1})
    prov.erro = ErroProvedorMapa("http")
    for i in range(CIRCUITO_FALHAS):
        with pytest.raises(MapaIndisponivel):
            central.buscar(f"termo {i}", 5)
    for i in range(10):  # aberto: não chama o provedor nem consome o teto
        with pytest.raises(MapaIndisponivel):
            central.buscar(f"outro {i}", 5)
    assert len(prov.chamadas) == CIRCUITO_FALHAS
    prov.erro = None
    assert central.reverter(A) == prov.endereco  # o disjuntor é por operação
    rel.t += CIRCUITO_ABERTURA_S + 1
    assert central.buscar("volta", 5) == prov.lugares  # usou a última unidade do teto


def test_sem_rota_e_422_e_nao_abre_o_disjuntor(prov: ProvedorMapaFalso) -> None:
    central = CentralMapa(prov)
    prov.erro = ErroProvedorMapa("sem_rota")
    for i in range(CIRCUITO_FALHAS + 2):
        with pytest.raises(RotaNaoEncontrada) as e:
            central.rota(Ponto(-10 - i / 10, -48), B)
        assert e.value.status == 422
    prov.erro = None
    assert central.rota(A, B) == prov.resposta_rota


@pytest.mark.parametrize("erro", [ErroProvedorMapa("recusada"), RuntimeError("ECO")])
def test_entradas_ruins_e_erros_internos_nao_abrem_o_disjuntor(
    prov: ProvedorMapaFalso, erro: Exception
) -> None:
    central = CentralMapa(prov)
    prov.erro = erro
    for i in range(CIRCUITO_FALHAS + 5):
        with pytest.raises((ConsultaRecusada, MapaIndisponivel)) as e:
            central.buscar(f"ruim {i}", 5)
        recusada = isinstance(erro, ErroProvedorMapa) and erro.tipo == "recusada"
        assert e.value.status == (422 if recusada else 503)
    assert len(prov.chamadas) == CIRCUITO_FALHAS + 5
    prov.erro = None
    assert central.buscar("bom", 5) == prov.lugares


@pytest.mark.parametrize("tipo", ["rede", "timeout", "http", "auth", "limite", "formato", "status"])
def test_falhas_do_provedor_abrem_o_disjuntor(prov: ProvedorMapaFalso, tipo: str) -> None:
    central = CentralMapa(prov)
    prov.erro = ErroProvedorMapa(tipo)
    for i in range(CIRCUITO_FALHAS + 3):
        with pytest.raises(MapaIndisponivel):
            central.buscar(f"termo {i}", 5)
    assert len(prov.chamadas) == CIRCUITO_FALHAS


def test_recusada_na_tentativa_meio_aberta_nao_prende_o_disjuntor(
    prov: ProvedorMapaFalso,
) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel)
    _abrir(central, prov)
    rel.t += CIRCUITO_ABERTURA_S + 1
    prov.erro = ErroProvedorMapa("recusada")
    with pytest.raises(ConsultaRecusada):
        central.buscar("ruim", 5)
    prov.erro = None
    assert central.buscar("bom", 5) == prov.lugares


def test_timeout_do_chamador_conta_uma_vez_e_na_hora(prov: ProvedorMapaFalso) -> None:
    prov.segurar = threading.Event()
    central = CentralMapa(prov, vagas=CIRCUITO_FALHAS, prazos={"rota": 0.05})
    circuito = central._circuitos["rota"]
    for i in range(CIRCUITO_FALHAS):
        with pytest.raises(MapaIndisponivel):
            central.rota(Ponto(-10 - i / 10, -48), B)
        assert circuito._falhas == i + 1
    assert circuito.aberto  # antes de as chamadas lentas terminarem
    prov.segurar.set()
    for _ in range(CIRCUITO_FALHAS):
        assert central._vagas.acquire(timeout=5)
    assert circuito._falhas == CIRCUITO_FALHAS and circuito.aberto


# ------------------------------------------------------------------ indisponibilidade (D2)
@pytest.mark.parametrize("tipo", ["rede", "timeout", "http", "auth", "limite", "status", "formato"])
def test_so_o_disjuntor_aberto_constata_indisponibilidade(
    prov: ProvedorMapaFalso, tipo: str
) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel)
    prov.erro = ErroProvedorMapa(tipo)
    for _ in range(CIRCUITO_FALHAS):
        assert central.indisponivel() is False  # falha isolada não basta
        with pytest.raises(MapaIndisponivel) as e:
            central.rota(A, B)
        assert e.value.motivo == tipo and tipo in MOTIVOS_TEXTO_LIVRE
    assert central.indisponivel() is True
    rel.t += CIRCUITO_ABERTURA_S + 1
    assert central.indisponivel() is False


def test_sucesso_de_outra_operacao_nao_encerra_a_indisponibilidade(
    prov: ProvedorMapaFalso,
) -> None:
    central = CentralMapa(prov)
    _abrir(central, prov)
    central.rota(A, B)
    assert central.indisponivel() is True


@pytest.mark.parametrize("tipo", ["sem_rota", "recusada", "interno"])
def test_outras_falhas_nao_constatam_indisponibilidade(prov: ProvedorMapaFalso, tipo: str) -> None:
    central = CentralMapa(prov)
    prov.erro = ErroProvedorMapa(tipo)
    for _ in range(CIRCUITO_FALHAS + 1):
        with pytest.raises((MapaIndisponivel, RotaNaoEncontrada, ConsultaRecusada)):
            central.rota(A, B)
    assert central.indisponivel() is False


def test_indisponivel_sem_provedor_com_teto_ou_disjuntor(prov: ProvedorMapaFalso) -> None:
    assert CentralMapa(None).indisponivel() is True
    central = CentralMapa(prov, tetos={"rota": 1})
    central.rota(A, B)
    assert central.indisponivel() is True
    with pytest.raises(MapaIndisponivel) as e:
        central.rota(B, A)
    assert e.value.motivo == "teto"
    central = CentralMapa(prov)
    _abrir(central, prov)
    with pytest.raises(MapaIndisponivel) as e:
        central.buscar("outro", 5)
    assert e.value.motivo == "disjuntor" and central.indisponivel() is True


# ------------------------------------------------------------------ falha do executor
def _abrir(central: CentralMapa, prov: ProvedorMapaFalso) -> None:
    prov.erro = ErroProvedorMapa("http")
    for i in range(CIRCUITO_FALHAS):
        with pytest.raises(MapaIndisponivel):
            central.buscar(f"falha {i}", 5)
    prov.erro = None


def test_falha_no_submit_nao_prende_disjuntor_cota_nem_vaga(
    prov: ProvedorMapaFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel, vagas=1, tetos={"buscar": CIRCUITO_FALHAS + 1})
    _abrir(central, prov)
    rel.t += CIRCUITO_ABERTURA_S + 1
    na_fila: list[Any] = []

    def submit(fn: Any, *args: Any) -> Any:  # entrou na fila, mas a thread não pôde ser criada
        na_fila.append((fn, args))
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as m:
        m.setattr(central._executor, "submit", submit)
        for _ in range(3):
            with pytest.raises(MapaIndisponivel) as e:
                central.buscar("volta", 5, usuario="u1")
            assert e.value.status == 503
    for fn, args in na_fila:  # o item abandonado não chama o provedor nem devolve a vaga de novo
        assert fn(*args) is None
    assert len(prov.chamadas) == CIRCUITO_FALHAS
    assert central.buscar("volta", 5, usuario="u1") == prov.lugares


# ------------------------------------------------------------------ uma chamada por usuário
def test_uma_chamada_em_curso_por_usuario(prov: ProvedorMapaFalso) -> None:
    prov.segurar = threading.Event()
    central = CentralMapa(prov)
    fio = threading.Thread(target=central.buscar, args=("um", 5), kwargs={"usuario": "u1"})
    fio.start()
    assert prov.entrou.acquire(timeout=5)
    with pytest.raises(ConsultaEmCurso) as e:
        central.rota(A, B, usuario="u1")  # vale para todas as operações
    assert (e.value.status, e.value.codigo, e.value.retry_after) == (429, "consulta_em_curso", 2)
    assert len(prov.chamadas) == 1
    outro = threading.Thread(target=central.rota, args=(A, B), kwargs={"usuario": "u2"})
    outro.start()
    assert prov.entrou.acquire(timeout=5)  # outro usuário não espera
    prov.segurar.set()
    for f in (fio, outro):
        f.join(5)
    assert central.rota(B, A, usuario="u1") == prov.resposta_rota  # trava devolvida
    assert central._em_curso == set()


def test_trava_do_usuario_fica_ate_a_chamada_lenta_terminar(prov: ProvedorMapaFalso) -> None:
    prov.segurar = threading.Event()
    central = CentralMapa(prov, prazos={"rota": 0.05})
    with pytest.raises(MapaIndisponivel):
        central.rota(A, B, usuario="u1")
    with pytest.raises(ConsultaEmCurso):
        central.buscar("forum", 5, usuario="u1")
    prov.segurar.set()
    for _ in range(3):  # as 3 vagas livres = a chamada lenta terminou
        assert central._vagas.acquire(timeout=5)
    for _ in range(3):
        central._vagas.release()
    assert central.buscar("forum", 5, usuario="u1") == prov.lugares


@pytest.mark.parametrize("erro", [ErroProvedorMapa("http"), ErroProvedorMapa("recusada")])
def test_erro_devolve_a_trava_do_usuario(prov: ProvedorMapaFalso, erro: Exception) -> None:
    central = CentralMapa(prov)
    prov.erro = erro
    with pytest.raises((MapaIndisponivel, ConsultaRecusada)):
        central.buscar("forum", 5, usuario="u1")
    prov.erro = None
    assert central.buscar("forum", 5, usuario="u1") == prov.lugares


def test_usuario_fora_do_cache_do_provedor_e_do_log(
    prov: ProvedorMapaFalso, caplog: pytest.LogCaptureFixture
) -> None:
    central = CentralMapa(prov)
    with caplog.at_level(logging.DEBUG):
        central.buscar("forum", 5, usuario="id-secreto")
        prov.erro = ErroProvedorMapa("http")
        with pytest.raises(MapaIndisponivel):
            central.rota(A, B, usuario="id-secreto")
    guardado = [c._dados for c in central._caches.values()]
    for onde in (caplog.text, repr(prov.chamadas), repr(guardado)):
        assert "id-secreto" not in onde


# ------------------------------------------------------------------ cache: poda e limpeza
def test_cache_poda_na_leitura_mesmo_sem_gravar(prov: ProvedorMapaFalso) -> None:
    rel = Relogio()
    central = CentralMapa(prov, relogio=rel)
    central.buscar("um", 5)
    central.buscar("dois", 5)
    rel.t += TTL_CACHE_S + 1
    prov.erro = ErroProvedorMapa("http")  # a leitura não vira gravação
    with pytest.raises(MapaIndisponivel):
        central.buscar("tres", 5)
    assert len(central._caches["buscar"]) == 0


def test_limpar_cache_vale_tambem_para_a_chamada_em_curso(prov: ProvedorMapaFalso) -> None:
    central = CentralMapa(prov)
    central.rota(A, B)
    prov.segurar = threading.Event()
    fio = threading.Thread(target=central.buscar, args=("forum", 5))
    fio.start()
    prov.entrou.acquire(timeout=5)  # da rota
    assert prov.entrou.acquire(timeout=5)
    central.limpar_cache()
    prov.segurar.set()
    fio.join(5)
    assert [len(c) for c in central._caches.values()] == [0, 0, 0]


# ------------------------------------------------------------------ logs
def test_logs_so_com_tipos_fixos(prov: ProvedorMapaFalso, caplog) -> None:  # type: ignore[no-untyped-def]
    central = CentralMapa(prov)
    with caplog.at_level(logging.DEBUG):
        prov.erro = RuntimeError("ECO termosecreto -10.18412")
        for fn in (
            lambda: central.buscar("termosecreto", 5),
            lambda: central.reverter(A),
            lambda: central.rota(A, B),
        ):
            with pytest.raises(MapaIndisponivel):
                fn()
    assert "mapa_falha operacao=rota motivo=interno" in caplog.text
    for proibido in ("termosecreto", "10.18", "48.33", "ECO"):
        assert proibido not in caplog.text
