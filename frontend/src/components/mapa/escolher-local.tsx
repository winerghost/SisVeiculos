'use client';

import * as React from 'react';
import { ChevronLeft, CircleDot, LocateFixed, MapPin, Search } from 'lucide-react';
import { mapa } from '@/lib/api';
import { emFila } from '@/lib/mapa';
import type { LocalMapa, PontoMapa } from '@/lib/tipos';
import { cn } from '@/lib/utils';
import { Alerta } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Spinner } from '@/components/ui/spinner';
import { AtribuicaoMapa, Mapa } from './mapa';
import {
  ROTULO_SEM_ENDERECO,
  useErroMapa,
  type ErroMapa,
  type EstadoGeo,
  type EstadoTrajeto,
} from './use-trajeto';

export type Papel = 'origem' | 'destino';

const AVISO_GEO: Partial<Record<EstadoGeo, string>> = {
  negada:
    'A localização está bloqueada para este site. Para usá-la, libere a localização nas configurações do navegador ou do aparelho e toque em "Usar minha localização". Ou busque o endereço.',
  indisponivel: 'Não foi possível obter sua localização. Busque o endereço de origem.',
  imprecisa: 'Sua localização está imprecisa. Busque o endereço de origem.',
};

/** Aviso e nova tentativa da leitura de posição. */
function SituacaoOrigem({ t }: { t: EstadoTrajeto }) {
  if (t.geo === 'lendo') {
    return (
      <p role="status" className="flex items-center gap-2 text-texto-2">
        <Spinner /> Obtendo sua localização...
      </p>
    );
  }
  const aviso = AVISO_GEO[t.geo];
  return (
    <div className="flex flex-col gap-2">
      {aviso && !t.erroGeo ? (
        <p role="status" className="rounded-padrao border border-borda bg-fundo p-3 text-texto">
          {aviso}
        </p>
      ) : null}
      {t.erroGeo ? <Alerta>{t.erroGeo.mensagem}</Alerta> : null}
      <Button
        type="button"
        variante="contorno"
        className="self-start"
        onClick={() => void t.lerOrigem()}
      >
        <LocateFixed aria-hidden className="size-5" /> Usar minha localização
      </Button>
    </div>
  );
}

function ErroComRepeticao({ erro, repetir }: { erro: ErroMapa; repetir: () => void }) {
  return (
    <div className="flex flex-col gap-2">
      <Alerta>{erro.mensagem}</Alerta>
      {erro.passageiro ? (
        <Button type="button" variante="contorno" className="self-start" onClick={repetir}>
          Tentar de novo
        </Button>
      ) : null}
    </div>
  );
}

/** Conteúdo da escolha de um local: busca por botão, lista e toque no mapa (mockup 82). */
function Conteudo({
  papel,
  t,
  aoTrocarOrigem,
  aoConfirmar,
}: {
  papel: Papel;
  t: EstadoTrajeto;
  aoTrocarOrigem: () => void;
  aoConfirmar: () => void;
}) {
  const montarErro = useErroMapa();
  const [texto, setTexto] = React.useState('');
  const [itens, setItens] = React.useState<LocalMapa[] | null>(null);
  const [ocupado, setOcupado] = React.useState<'busca' | 'toque' | null>(null);
  const [falha, setFalha] = React.useState<{ erro: ErroMapa; repetir: () => void } | null>(null);
  const [aviso, setAviso] = React.useState<string | null>(null);
  // Só a consulta mais recente vale (a pessoa pode tocar de novo antes da resposta).
  const consulta = React.useRef(0);
  React.useEffect(
    () => () => {
      consulta.current += 1;
    },
    [],
  );

  const selecionado = t.candidatos[papel];
  const escolher = (local: LocalMapa) => {
    setAviso(null);
    setFalha(null);
    t.candidatar(papel, local);
  };

  async function consultar<T>(
    tipo: 'busca' | 'toque',
    chamada: () => Promise<T>,
    aoResponder: (r: T) => void,
    repetir: () => void,
  ) {
    const minha = ++consulta.current;
    setOcupado(tipo);
    setFalha(null);
    setAviso(null);
    try {
      const r = await emFila(async () => (minha === consulta.current ? chamada() : null));
      if (r === null || minha !== consulta.current) return;
      aoResponder(r);
    } catch (e) {
      if (minha !== consulta.current) return;
      const erro = montarErro(e);
      setFalha({ erro, repetir });
      if (erro.status === 503) t.recarregarConfig(); // a reserva de texto pode ter sido liberada
    }
    setOcupado(null);
  }

  function buscar(q: string) {
    // Duas casas (~1 km) bastam para orientar a busca.
    const foco = t.posicao
      ? {
          latitude: Number(t.posicao.latitude.toFixed(2)),
          longitude: Number(t.posicao.longitude.toFixed(2)),
        }
      : undefined;
    void consultar(
      'busca',
      () => mapa.buscar({ q, ...(foco ? { foco } : {}) }),
      (r) => setItens(r.itens),
      () => buscar(q),
    );
  }

  function tocar(p: PontoMapa) {
    void consultar(
      'toque',
      () => mapa.reverter(p),
      ({ rotulo }) => {
        if (rotulo) escolher({ ...p, rotulo });
        else if (papel === 'origem') escolher({ ...p, rotulo: ROTULO_SEM_ENDERECO });
        else {
          setAviso(
            'Este ponto não tem endereço conhecido. Toque em outro ponto ou busque o destino.',
          );
        }
      },
      () => tocar(p),
    );
  }

  const { rota } = t;
  const pontoRecusado =
    rota.erro !== null && (rota.erro.status === 400 || rota.erro.status === 422);

  return (
    <>
      <div className="flex flex-1 flex-col gap-4 overflow-y-auto overscroll-contain px-5 pt-2 pb-4">
        {papel === 'destino' ? (
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <CircleDot aria-hidden className="size-5 shrink-0 text-primaria" />
              <p className="min-w-0 flex-1 break-words text-texto-2">
                {t.origem ? (
                  <>
                    Saindo de <strong className="text-texto">{t.origem.rotulo}</strong>
                  </>
                ) : (
                  'Origem ainda não definida'
                )}
              </p>
              <Button type="button" variante="link" onClick={aoTrocarOrigem}>
                {t.origem ? 'Alterar origem' : 'Definir origem'}
              </Button>
            </div>
            {t.usandoReserva ? (
              <p role="status" className="text-sm text-texto-2">
                Sem a sua localização, a origem sugerida é a sede. Altere se for outra.
              </p>
            ) : null}
            {!t.origem || t.usandoReserva ? <SituacaoOrigem t={t} /> : null}
          </div>
        ) : (
          <SituacaoOrigem t={t} />
        )}

        <form
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            buscar(texto);
          }}
        >
          <Label htmlFor="busca-local">
            {papel === 'destino' ? 'Buscar o destino' : 'Buscar a origem'}
          </Label>
          <div className="flex gap-2">
            <Input
              id="busca-local"
              required
              autoComplete="off"
              enterKeyHint="search"
              maxLength={t.config?.limites.consulta_max}
              placeholder="Endereço ou nome do local"
              value={texto}
              onChange={(e) => setTexto(e.target.value)}
              className="min-w-0 flex-1 focus-visible:border-foco"
            />
            <Button type="submit" carregando={ocupado === 'busca'}>
              <Search aria-hidden className="size-5" /> Buscar
            </Button>
          </div>
        </form>

        {falha ? <ErroComRepeticao erro={falha.erro} repetir={falha.repetir} /> : null}
        {t.textoLivre && falha ? (
          <p role="status" className="text-texto-2">
            Você pode voltar ao formulário e descrever o trajeto no campo de texto.
          </p>
        ) : null}
        {aviso ? (
          <p role="status" className="rounded-padrao border border-borda bg-fundo p-3">
            {aviso}
          </p>
        ) : null}

        <p role="status" className="sr-only">
          {ocupado === 'busca'
            ? 'Buscando...'
            : itens && itens.length > 0
              ? `${itens.length} ${itens.length === 1 ? 'resultado' : 'resultados'}`
              : ''}
        </p>
        {itens && itens.length === 0 ? (
          <p role="status" className="text-texto-2">
            Nenhum local encontrado. Tente outro nome ou toque no mapa.
          </p>
        ) : null}
        {itens && itens.length > 0 ? (
          <div>
            <ul
              aria-label="Resultados da busca"
              className="lista-animada overflow-hidden rounded-xl border border-borda"
            >
              {itens.map((l, i) => {
                const ativo = l === selecionado;
                return (
                  <li key={i} className="border-b border-borda last:border-b-0">
                    <button
                      type="button"
                      aria-pressed={ativo}
                      onClick={() => escolher(l)}
                      className={cn(
                        'flex min-h-14 w-full items-center gap-3 px-4 py-2 text-left focus-visible:-outline-offset-3',
                        ativo ? 'bg-[#e8f0fb]' : 'bg-white',
                      )}
                    >
                      <MapPin
                        aria-hidden
                        className={cn('size-5 shrink-0', ativo ? 'text-erro' : 'text-texto-2')}
                      />
                      <span className="min-w-0 flex-1 break-words">{l.rotulo}</span>
                      {ativo ? (
                        <span className="text-sm font-semibold text-primaria">Selecionado</span>
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
            <AtribuicaoMapa />
          </div>
        ) : null}

        <div>
          <p className="mb-2 text-texto-2">
            {ocupado === 'toque'
              ? 'Buscando o endereço do ponto...'
              : papel === 'destino'
                ? 'Toque no mapa ou use a busca para ajustar o ponto de destino.'
                : 'Toque no mapa ou use a busca para ajustar o ponto de origem.'}
          </p>
          <Mapa
            rotulo={papel === 'destino' ? 'Mapa do destino' : 'Mapa da origem'}
            origem={t.origemNaRota}
            destino={t.destinoNaRota}
            geometria={rota.rota?.geometria ?? null}
            centro={t.posicao ?? t.config?.origem_padrao ?? null}
            aoTocar={tocar}
            className="h-80"
          />
          <AtribuicaoMapa />
        </div>
      </div>

      <div className="border-t border-borda bg-white px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        {selecionado ? (
          <p className="mb-2 break-words">
            <span className="text-texto-2">Selecionado: </span>
            {selecionado.rotulo}
          </p>
        ) : null}
        {rota.calculando ? (
          <p role="status" className="mb-2 flex items-center gap-2 text-texto-2">
            <Spinner /> Calculando a rota...
          </p>
        ) : null}
        {rota.rota ? (
          <p role="status" className="mb-2 flex items-center justify-between gap-3">
            <span className="text-texto-2">Rota calculada</span>
            <span className="text-lg font-semibold text-primaria">
              {rota.rota.distancia_texto} · {rota.rota.duracao_texto}
            </span>
          </p>
        ) : null}
        {rota.erro ? (
          <div className="mb-2">
            <ErroComRepeticao erro={rota.erro} repetir={rota.repetir} />
          </div>
        ) : null}
        <Button
          type="button"
          tamanho="cheio"
          disabled={!selecionado || pontoRecusado}
          onClick={aoConfirmar}
        >
          {papel === 'destino' ? 'Usar este destino' : 'Usar esta origem'}
        </Button>
      </div>
    </>
  );
}

/**
 * Camada de tela cheia em <dialog> modal nativo: foco preso, Esc fecha e o formulário (que fica
 * montado por baixo) não perde nada. Deve ser montada FORA do <form>.
 */
export function EscolherLocal({
  papel,
  t,
  aoVoltar,
  aoFechar,
  aoTrocarOrigem,
  aoConfirmar,
}: {
  papel: Papel;
  t: EstadoTrajeto;
  /** Seta do cabeçalho (pode voltar do ajuste da origem para o destino). */
  aoVoltar: () => void;
  aoFechar: () => void;
  aoTrocarOrigem: () => void;
  aoConfirmar: () => void;
}) {
  const ref = React.useRef<HTMLDialogElement>(null);
  const titulo = React.useRef<HTMLHeadingElement>(null);

  React.useLayoutEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (!d.open) d.showModal();
    // close() devolve o foco ao botão que abriu a camada.
    return () => d.close();
  }, []);

  // Troca entre destino e origem: o leitor de tela anuncia o novo título.
  React.useEffect(() => {
    titulo.current?.focus();
  }, [papel]);

  return (
    <dialog
      ref={ref}
      aria-labelledby="titulo-escolher-local"
      onCancel={(e) => {
        e.preventDefault();
        aoFechar();
      }}
      onClose={() => {
        // O navegador pode fechar sem `cancel`. Aberto ou já desmontado, o evento é antigo.
        if (ref.current && !ref.current.open) aoFechar();
      }}
      className="dialogo-entra m-0 h-dvh max-h-none w-full max-w-none bg-white p-0 text-texto"
    >
      <div className="mx-auto flex h-full max-w-md flex-col bg-white">
        <header className="flex items-center gap-2 px-3 pt-[max(1.25rem,env(safe-area-inset-top))]">
          <button
            type="button"
            aria-label="Voltar"
            onClick={aoVoltar}
            className="flex size-11 items-center justify-center rounded-full"
          >
            <ChevronLeft aria-hidden />
          </button>
          <h2
            ref={titulo}
            id="titulo-escolher-local"
            tabIndex={-1}
            className="text-2xl font-semibold outline-none"
          >
            {papel === 'destino' ? 'Destino' : 'Origem'}
          </h2>
        </header>
        <Conteudo
          key={papel}
          papel={papel}
          t={t}
          aoTrocarOrigem={aoTrocarOrigem}
          aoConfirmar={aoConfirmar}
        />
      </div>
    </dialog>
  );
}
