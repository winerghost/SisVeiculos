'use client';

import * as React from 'react';

/**
 * Camada de tela cheia na mesma rota: o botão Voltar do aparelho fecha a camada em vez de sair da
 * página. A entrada do histórico repete o estado do Next (mesma rota e URL) e não leva dado nenhum.
 */
export function useCamada<T>() {
  const [aberta, setAberta] = React.useState<T | null>(null);
  const temEntrada = React.useRef(false);

  React.useEffect(() => {
    const aoVoltar = () => {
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
    window.history.pushState(window.history.state, '');
  }, []);

  const fechar = React.useCallback(() => {
    if (!temEntrada.current) return;
    temEntrada.current = false;
    setAberta(null);
    window.history.back();
  }, []);

  return { aberta, abrir, fechar };
}
