'use client';

import * as React from 'react';
import { Alerta } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Dialogo } from '@/components/ui/dialogo';
import { Textarea } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ResultadoAcao } from '@/lib/use-acao';

/** Ações que a API só aceita com `motivo` no corpo. */
export type AcaoMotivo = 'negar' | 'cancelar';

export const ehAcaoMotivo = (a: string): a is AcaoMotivo => a === 'negar' || a === 'cancelar';

// Só apresentação.
const TITULO: Record<AcaoMotivo, string> = {
  negar: 'Motivo da negação',
  cancelar: 'Motivo do cancelamento',
};
const ENVIANDO: Record<AcaoMotivo, string> = {
  negar: 'Negando...',
  cancelar: 'Cancelando...',
};

/** Limite de digitação (UX); a API apara, limita e valida o texto. */
const MAX_MOTIVO = 500;

/**
 * Pede o motivo antes de negar ou cancelar. Esc e clique no fundo só fecham sem texto digitado e
 * fora do envio; "Voltar" fecha sempre, exceto durante o envio. Se a API recusar, o diálogo fica
 * aberto com o texto e mostra a mensagem recebida. Nenhuma regra de negócio aqui: o servidor
 * decide se aceita o motivo.
 */
export function DialogoMotivo({
  acao,
  ocupado = false,
  onConfirmar,
  onFechar,
}: {
  /** Ação pedida; null = fechado. */
  acao: AcaoMotivo | null;
  /** Outra ação em curso na tela: "Confirmar" fica desabilitado. */
  ocupado?: boolean;
  /** Envia a ação com o motivo. Sem resultado (void) = sucesso. */
  onConfirmar: (motivo: string) => void | Promise<ResultadoAcao | void>;
  onFechar: () => void;
}) {
  const [motivo, setMotivo] = React.useState('');
  const [erro, setErro] = React.useState<string | null>(null);
  const [enviando, setEnviando] = React.useState(false);
  const enviandoRef = React.useRef(false);
  const idCampo = React.useId();
  const idDica = React.useId();
  const idErro = React.useId();

  // Cada abertura começa limpa (ajuste de estado na renderização, sem efeito).
  const [abertaPara, setAbertaPara] = React.useState<AcaoMotivo | null>(acao);
  if (abertaPara !== acao) {
    setAbertaPara(acao);
    if (acao) {
      setMotivo('');
      setErro(null);
    }
  }

  const vazio = motivo.trim() === '';

  const fechar = () => {
    if (!enviandoRef.current) onFechar();
  };

  const enviar = async (e: React.FormEvent) => {
    e.preventDefault();
    if (enviandoRef.current || vazio || ocupado) return;
    enviandoRef.current = true;
    setEnviando(true);
    setErro(null);
    let concluido = false;
    try {
      const r = await onConfirmar(motivo);
      if (r && !r.ok) {
        if (r.erro) setErro(r.erro);
      } else {
        concluido = true;
      }
    } catch (err) {
      setErro(err instanceof Error ? err.message : 'Não foi possível concluir a ação.');
    } finally {
      enviandoRef.current = false;
      setEnviando(false);
    }
    if (concluido) onFechar();
  };

  return (
    <Dialogo
      aberto={acao !== null}
      role="dialog"
      titulo={acao ? TITULO[acao] : ''}
      descricao="Esta ação não pode ser desfeita."
      // Com texto digitado ou durante o envio, Esc e clique no fundo não fecham.
      bloqueado={enviando || motivo !== ''}
      onFechar={fechar}
    >
      <form onSubmit={(e) => void enviar(e)} className="flex flex-col gap-3">
        <div>
          <Label htmlFor={idCampo}>Motivo</Label>
          <Textarea
            id={idCampo}
            name="motivo"
            required
            maxLength={MAX_MOTIVO}
            rows={4}
            data-autofocus
            value={motivo}
            readOnly={enviando}
            aria-describedby={erro ? `${idDica} ${idErro}` : idDica}
            aria-invalid={erro ? true : undefined}
            onChange={(e) => setMotivo(e.target.value)}
          />
          <p id={idDica} className="mt-1 text-sm text-texto-2">
            Até {MAX_MOTIVO} caracteres.
          </p>
        </div>
        {erro ? <Alerta id={idErro}>{erro}</Alerta> : null}
        <Button
          type="submit"
          tamanho="cheio"
          variante={acao === 'negar' ? 'perigo' : 'primario'}
          disabled={vazio || ocupado}
          carregando={enviando}
        >
          {enviando && acao ? ENVIANDO[acao] : 'Confirmar'}
        </Button>
        <Button
          type="button"
          tamanho="cheio"
          variante="contorno"
          disabled={enviando}
          onClick={fechar}
        >
          Voltar
        </Button>
      </form>
    </Dialogo>
  );
}
