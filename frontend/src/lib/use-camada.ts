'use client';

import * as React from 'react';

/**
 * Camada de tela cheia na mesma rota: o botão Voltar do aparelho fecha a camada em vez de sair da
 * página. A entrada do histórico repete o estado do Next (mesma rota e URL) e não leva dado nenhum.
 */
export function useCamada<T>() {
  const [aberta, setAberta] = React.useState<T | null>(null);
  const temEntrada = React.useRef(false);
  /** O history.back() de fechar() é assíncrono: o popstate dele ainda vai chegar. */
  const voltando = React.useRef(false);

  React.useEffect(() => {
    const aoVoltar = () => {
      if (voltando.current) {
        // Popstate do próprio fechar(). Reaberta nesse meio-tempo: só agora ganha a sua entrada.
        voltando.current = false;
        if (temEntrada.current) window.history.pushState(window.history.state, '');
        return;
      }
      if (!temEntrada.current) return;
      temEntrada.current = false;
      setAberta(null);
    };
    window.addEventListener('popstate', aoVoltar);
    return () => window.removeEventListener('popstate', aoVoltar);
  }, []);

  /** Abre, ou troca o conteúdo se já estiver aberta (sem nova entrada no histórico). */
  const abrir = React.useCallback((valor: T) => {
    setAberta(valor);
    if (temEntrada.current) return;
    temEntrada.current = true;
    if (!voltando.current) window.history.pushState(window.history.state, '');
  }, []);

  const fechar = React.useCallback(() => {
    if (!temEntrada.current) return;
    temEntrada.current = false;
    setAberta(null);
    if (voltando.current) return; // reaberta sem entrada ainda: nada a desfazer
    voltando.current = true;
    window.history.back();
  }, []);

  return { aberta, abrir, fechar };
}
