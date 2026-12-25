import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ApiError } from '../api/errors';
import { createQueryClient } from '../data/queryClient';
import { QueryBoundary } from './QueryBoundary';

function Probe({ load }: { load: () => Promise<string> }) {
  const query = useQuery({ queryKey: ['probe'], queryFn: load });
  return (
    <QueryBoundary query={query} loadingText="Cargando…" errorTitle="No se ha podido cargar.">
      {(data) => <p>{data}</p>}
    </QueryBoundary>
  );
}

describe('QueryBoundary con 429', () => {
  it('reintenta solo tras el Retry-After y, mientras tanto, explica la espera', async () => {
    let calls = 0;
    const load = () => {
      calls += 1;
      if (calls === 1) {
        return Promise.reject(new ApiError('rateLimited', { status: 429, retryAfterSeconds: 1 }));
      }
      return Promise.resolve('Datos cargados');
    };
    render(
      <QueryClientProvider client={createQueryClient()}>
        <Probe load={load} />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByText(/Cargando… El servidor ha recibido demasiadas peticiones seguidas/),
    ).toBeInTheDocument();
    expect(await screen.findByText('Datos cargados')).toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it('con Retry-After de más de un minuto no reintenta solo: error y «Reintentar»', async () => {
    let calls = 0;
    const load = () => {
      calls += 1;
      return Promise.reject(new ApiError('rateLimited', { status: 429, retryAfterSeconds: 3600 }));
    };
    render(
      <QueryClientProvider client={createQueryClient()}>
        <Probe load={load} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('No se ha podido cargar.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    expect(calls).toBe(1);
  });
});

describe('QueryBoundary: espera del Retry-After en el aviso y errores 400', () => {
  /** Carga bien la primera vez y después falla con `error` (datos anteriores a la vista). */
  function renderFailingRefresh(error: ApiError) {
    let calls = 0;
    const queryClient = createQueryClient({ retry: false });
    const load = () => {
      calls += 1;
      return calls === 1 ? Promise.resolve('Datos cargados') : Promise.reject(error);
    };
    render(
      <QueryClientProvider client={queryClient}>
        <Probe load={load} />
      </QueryClientProvider>,
    );
    return queryClient;
  }

  it.each([
    [30, /Espera 30 segundos antes de reintentar/],
    [3600, /Espera 3600 segundos antes de reintentar/],
    [3601, /Vuelve a intentarlo más tarde/],
    [1e23, /Vuelve a intentarlo más tarde/],
  ])('Retry-After de %s s: %s', async (seconds, text) => {
    const queryClient = renderFailingRefresh(
      new ApiError('rateLimited', { status: 429, retryAfterSeconds: seconds }),
    );
    await screen.findByText('Datos cargados');
    void queryClient.refetchQueries({ queryKey: ['probe'] });
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(/e\+/)).not.toBeInTheDocument();
  });

  it('un 400 explica el motivo del servidor y no ofrece «Reintentar» (se repetiría igual)', async () => {
    const load = () =>
      Promise.reject(
        new ApiError('validation', { status: 400, body: { search: ['Motivo del servidor.'] } }),
      );
    render(
      <QueryClientProvider client={createQueryClient({ retry: false })}>
        <Probe load={load} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('No se ha podido cargar.')).toBeInTheDocument();
    expect(screen.getByText(/Motivo del servidor/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  });
});
