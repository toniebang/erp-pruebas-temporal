import { useEffect } from 'react';
import { type Location, type NavigateFunction, useLocation, useNavigate } from 'react-router';

/** Lo que ve el router en cada momento: la dirección actual y cómo navegar (Atrás). */
export interface RouterProbe {
  location: Location | null;
  navigate: NavigateFunction | null;
}

/** Avisa de cada cambio de dirección del router de la prueba. */
export function RouterSpy({ onChange }: { onChange: (probe: RouterProbe) => void }) {
  const location = useLocation();
  const navigate = useNavigate();
  useEffect(() => {
    onChange({ location, navigate });
  }, [onChange, location, navigate]);
  return null;
}
