'use client';

import * as React from 'react';
import { ApiErro, mapa } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { lerPosicaoUnica } from '@/lib/geolocalizacao';
import { emFila } from '@/lib/mapa';
import type { ConfigMapa, LocalMapa, PontoMapa, RotaMapa } from '@/lib/tipos';

/** Mesmo rótulo que o servidor grava quando a origem não tem endereço conhecido. */
export const ROTULO_SEM_ENDERECO = 'Ponto escolhido no mapa';

/** Leitura com erro maior que isto não vira origem: só orienta a busca (apresentação). */
const PRECISAO_MAXIMA_M = 1000;

export interface ErroMapa {
  mensagem: string;
  /** Falha passageira (429, 503 ou sem conexão): cabe tentar de novo. */
  passageiro: boolean;
  status: number;
}

/** Guarda a mensagem da API como veio; 401/403 seguem o tratamento padrão. */
export function useErroMapa() {
  const { tratarErro } = useAuth();
  return React.useCallback(
    (e: unknown): ErroMapa => {
      const status = e instanceof ApiErro ? e.status : 0;
      return {
        mensagem: tratarErro(e),
        passageiro: status === 0 || status === 429 || status === 503,
        status,
      };
    },
    [tratarErro],
  );
}

export type EstadoGeo =
  'parada' | 'lendo' | 'ok' | 'negada' | 'indisponivel' | 'imprecisa' | 'sem_rotulo';

/** Rota entre os dois pontos, recalculada pela API quando um deles muda. */
function useRota(origem: LocalMapa | null, destino: LocalMapa | null, aoFalhar: () => void) {
  const montarErro = useErroMapa();
  const [tentativa, setTentativa] = React.useState(0);
  const [resposta, setResposta] = React.useState<{
    origem: LocalMapa;
    destino: LocalMapa;
    tentativa: number;
    rota: RotaMapa | null;
    erro: ErroMapa | null;
  } | null>(null);

  React.useEffect(() => {
    if (!origem || !destino) return;
    let ativo = true;
    const base = { origem, destino, tentativa };
    emFila(async () =>
      ativo
        ? mapa.rota({
            origem: { latitude: origem.latitude, longitude: origem.longitude },
            destino: { latitude: destino.latitude, longitude: destino.longitude },
          })
        : null,
    )
      .then((rota) => {
        if (ativo && rota) setResposta({ ...base, rota, erro: null });
      })
      .catch((e: unknown) => {
        if (!ativo) return;
        const erro = montarErro(e);
        setResposta({ ...base, rota: null, erro });
        if (erro.status === 503) aoFalhar();
      });
    return () => {
      ativo = false;
    };
  }, [origem, destino, tentativa, montarErro, aoFalhar]);

  const atual =
    resposta &&
    resposta.origem === origem &&
    resposta.destino === destino &&
    resposta.tentativa === tentativa
      ? resposta
      : null;
  return {
    rota: atual?.rota ?? null,
    erro: atual?.erro ?? null,
    calculando: origem !== null && destino !== null && atual === null,
    repetir: () => setTentativa((n) => n + 1),
  };
}

interface Candidatos {
  origem: LocalMapa | null;
  destino: LocalMapa | null;
}
const SEM_CANDIDATOS: Candidatos = { origem: null, destino: null };

/**
 * Estado do trajeto no formulário. Só em memória: nada vai para URL, storage ou log. `ligado` é
 * fixado pelo chamador na montagem; desligado, nada é consultado.
 */
export function useTrajeto(ligado: boolean, camadaAberta: boolean) {
  const montarErro = useErroMapa();
  const [config, setConfig] = React.useState<ConfigMapa | null>(null);
  const [textoLivre, setTextoLivre] = React.useState(false);
  const [escolhida, setEscolhida] = React.useState<LocalMapa | null>(null);
  const [destino, setDestino] = React.useState<LocalMapa | null>(null);
  /** Pontos em avaliação na camada, ainda não confirmados (só valem com ela aberta). */
  const [candidatos, setCandidatos] = React.useState<Candidatos>(SEM_CANDIDATOS);
  const [posicao, setPosicao] = React.useState<PontoMapa | null>(null);
  const [geo, setGeo] = React.useState<EstadoGeo>('parada');
  const [erroGeo, setErroGeo] = React.useState<ErroMapa | null>(null);
  const tentouGeo = React.useRef(false);
  const montado = React.useRef(true);
  // Cada leitura tem um número: escolher a origem à mão invalida a leitura em andamento.
  const leitura = React.useRef(0);

  React.useEffect(() => {
    montado.current = true;
    return () => {
      montado.current = false;
    };
  }, []);

  // Falha aqui não bloqueia: a busca e o envio mostram o erro da API.
  const recarregarConfig = React.useCallback(() => {
    mapa
      .config()
      .then((c) => {
        if (!montado.current) return;
        setConfig(c);
        if (c.texto_livre_permitido) setTextoLivre(true);
      })
      .catch(() => undefined);
  }, []);

  React.useEffect(() => {
    if (ligado) recarregarConfig();
  }, [ligado, recarregarConfig]);

  const lerOrigem = React.useCallback(async () => {
    tentouGeo.current = true;
    const minha = ++leitura.current;
    const valida = () => montado.current && minha === leitura.current;
    setGeo('lendo');
    setErroGeo(null);
    const r = await lerPosicaoUnica();
    if (!montado.current) return;
    if (r.tipo !== 'ok') {
      if (valida()) setGeo(r.tipo);
      return;
    }
    const ponto = { latitude: r.posicao.latitude, longitude: r.posicao.longitude };
    setPosicao(ponto);
    if (!valida()) return;
    if (r.posicao.precisao_m !== undefined && r.posicao.precisao_m > PRECISAO_MAXIMA_M) {
      setGeo('imprecisa');
      return;
    }
    try {
      const { rotulo } = await emFila(() => mapa.reverter(ponto));
      if (!valida()) return;
      setEscolhida({ ...ponto, rotulo: rotulo ?? ROTULO_SEM_ENDERECO });
      setGeo('ok');
    } catch (e) {
      if (!valida()) return;
      const erro = montarErro(e);
      setErroGeo(erro);
      setGeo('sem_rotulo');
      if (erro.status === 503) recarregarConfig();
    }
  }, [montarErro, recarregarConfig]);

  /** Uma leitura ao abrir o seletor sem origem; as seguintes só por botão. */
  const lerOrigemSeFaltar = () => {
    if (!tentouGeo.current && !escolhida) void lerOrigem();
  };

  const definirOrigem = (l: LocalMapa) => {
    leitura.current += 1;
    tentouGeo.current = true;
    setEscolhida(l);
    setGeo((g) => (g === 'lendo' ? 'parada' : g));
    setErroGeo(null);
  };

  // Sem posição utilizável, a sede configurada no servidor (se vier) é a reserva.
  const semPosicao =
    geo === 'negada' || geo === 'indisponivel' || geo === 'imprecisa' || geo === 'sem_rotulo';
  const origem = escolhida ?? (semPosicao ? (config?.origem_padrao ?? null) : null);
  const usandoReserva = escolhida === null && origem !== null;

  const emAvaliacao = camadaAberta ? candidatos : SEM_CANDIDATOS;
  const origemNaRota = emAvaliacao.origem ?? origem;
  const destinoNaRota = emAvaliacao.destino ?? destino;
  const rota = useRota(origemNaRota, destinoNaRota, recarregarConfig);

  return {
    config,
    textoLivre,
    permitirTexto: () => setTextoLivre(true),
    origem,
    usandoReserva,
    destino,
    candidatos: emAvaliacao,
    candidatar: (papel: 'origem' | 'destino', local: LocalMapa | null) =>
      setCandidatos((c) => ({ ...c, [papel]: local })),
    limparCandidatos: () => setCandidatos(SEM_CANDIDATOS),
    origemNaRota,
    destinoNaRota,
    definirOrigem,
    setDestino,
    posicao,
    geo,
    erroGeo,
    lerOrigem,
    lerOrigemSeFaltar,
    rota,
    recarregarConfig,
  };
}

export type EstadoTrajeto = ReturnType<typeof useTrajeto>;
