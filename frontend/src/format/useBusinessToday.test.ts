import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { msUntilNextMidnight, useBusinessToday } from './useBusinessToday';

afterEach(() => {
  vi.useRealTimers();
});

describe('msUntilNextMidnight', () => {
  it('cuenta hasta la medianoche de la zona pedida (más un segundo de margen)', () => {
    // 22:59:00Z = 23:59:00 en Malabo (UTC+1): faltan 60 s.
    expect(msUntilNextMidnight('Africa/Malabo', new Date('2026-12-31T22:59:00Z'))).toBe(61_000);
    expect(msUntilNextMidnight('UTC', new Date('2026-12-31T22:59:00Z'))).toBe(3_661_000);
  });
});

describe('useBusinessToday', () => {
  it('cambia de día al pasar la medianoche de Malabo con la aplicación abierta', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-31T22:59:30Z'));
    const { result } = renderHook(() => useBusinessToday());
    expect(result.current).toBe('2026-12-31');
    act(() => {
      vi.advanceTimersByTime(29_000);
    });
    expect(result.current).toBe('2026-12-31');
    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(result.current).toBe('2027-01-01');
    // Se reprograma para la siguiente medianoche.
    act(() => {
      vi.advanceTimersByTime(24 * 60 * 60 * 1000);
    });
    expect(result.current).toBe('2027-01-02');
  });

  it('al desmontar no deja temporizadores ni escuchas', () => {
    vi.useFakeTimers();
    const { unmount } = renderHook(() => useBusinessToday());
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
